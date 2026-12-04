#!/usr/bin/env bash
# WP-Cron from the host cron (infra/wp-cron.sh, the pool line in
# infra/php-sites.sh, and check_php_wp_cron in infra/converge.sh status).
# Checks:
#   1. the AMPAS and Guilds pools set DISABLE_WP_CRON; the RSVP pool does not;
#   2. cloud-init.sh sources the installer and calls it after the PDF previews;
#   3. wp_cron_converge renders one line per site with that site's PHP;
#   4. status: current, then a pool without the line and a cron line on the
#      wrong PHP version each fail.
# install is stubbed; files land in a temporary folder.
# Exit status is the number of failed checks.
set -Eeuo pipefail

TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INFRA_DIR="$(dirname "$TESTS_DIR")"
REPO_DIR="$(dirname "$INFRA_DIR")"
FAILURES=0

check() {
  local name=$1 actual=$2 expected=$3
  if [[ "$actual" == "$expected" ]]; then
    printf 'ok    %s\n' "$name"
  else
    printf 'FAIL  %s\n      want: %s\n      got:  %s\n' "$name" "$expected" "$actual"
    FAILURES=$((FAILURES + 1))
  fi
}

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
AMAZON_SERVER_ROOT="$REPO_DIR"
export PHP_SYSROOT="${WORK_DIR}/root"
PHP_FPM_LOG_ROOT='/var/log/php-fpm'
RSVP_PHP_VERSION='8.4'
AMPAS_PHP_VERSION='8.3'
GUILDS_PHP_VERSION='8.4'
PHP_CLI_VERSION='8.4'
OWNED_FILES=()
# shellcheck source=infra/php-sites.sh
source "${INFRA_DIR}/php-sites.sh"
# shellcheck disable=SC2329
own_file() { OWNED_FILES+=("$@"); }
# shellcheck disable=SC2329
install() {
  local -a args=()
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -o | -g | -m) shift 2 ;;
      *) args+=("$1"); shift ;;
    esac
  done
  command cp "${args[@]}"
}

printf '== pools\n'
for site in rsvp ampas guilds; do
  mkdir -p "$(php_pool_dir "$(php_site_version "$site")")"
  php_write_pool "$site"
done
pool() { printf '%s/%s.conf' "$(php_pool_dir "$(php_site_version "$1")")" "$1"; }
check 'ampas pool sets DISABLE_WP_CRON' "$(grep -cxF 'env[DISABLE_WP_CRON] = true' "$(pool ampas)")" '1'
check 'guilds pool sets DISABLE_WP_CRON' "$(grep -cxF 'env[DISABLE_WP_CRON] = true' "$(pool guilds)")" '1'
check 'rsvp pool leaves it alone' "$(grep -c 'DISABLE_WP_CRON' "$(pool rsvp)" || true)" '0'

printf '== cloud-init.sh\n'
cloud_init="${INFRA_DIR}/cloud-init.sh"
# shellcheck disable=SC2016  # the line as written in cloud-init.sh
check 'sources infra/wp-cron.sh' \
  "$(grep -cxF 'source "$(dirname "$SCRIPT_SOURCE")/wp-cron.sh"' "$cloud_init")" '1'
check 'installs after the PDF previews' \
  "$(grep -E '^(pdf_preview_converge|wp_cron_converge)$' "$cloud_init" | tr '\n' ' ')" \
  'pdf_preview_converge wp_cron_converge '

printf '== wp_cron_converge\n'
# shellcheck source=infra/wp-cron.sh
source "${INFRA_DIR}/wp-cron.sh"
WP_CRON_FILE="${WORK_DIR}/amazon-wp-cron"
wp_cron_converge
check 'one line per site' "$(grep -c '^\* \* \* \* \* www-data ' "$WP_CRON_FILE")" '2'
check 'ampas runs PHP 8.3' \
  "$(grep -c 'amazon-wp-cron-ampas.lock /usr/bin/php8.3 /var/www/html/amazon-studios-ampas/web/wp/wp-cron.php ' "$WP_CRON_FILE")" '1'
check 'guilds runs PHP 8.4' \
  "$(grep -c 'amazon-wp-cron-guilds.lock /usr/bin/php8.4 /var/www/html/amazon-studios-guilds/web/wp/wp-cron.php ' "$WP_CRON_FILE")" '1'
# shellcheck disable=SC2016  # a literal ${, left unrendered
check 'nothing left unrendered' "$(grep -c '\${' "$WP_CRON_FILE" || true)" '0'
check 'the cron file is owned' "${OWNED_FILES[*]: -1}" "$WP_CRON_FILE"

printf '== status\n'
# shellcheck source=infra/converge.sh
source "${INFRA_DIR}/converge.sh"
PHP_WP_CRON_FILE="$WP_CRON_FILE"
declare -gA PHP_SETTING=(
  [ampas_version]='8.3' [ampas_pool]="$(pool ampas)"
  [guilds_version]='8.4' [guilds_pool]="$(pool guilds)"
)
run() {
  PHP_LINES=()
  PHP_PROBLEMS=()
  check_php_wp_cron
}
run
check 'current: both ok' "$(printf '%s\n' "${PHP_LINES[@]}" | grep -c '^  ok .* wp-cron ')" '2'
sed -i '/DISABLE_WP_CRON/d' "$(pool ampas)"
PHP_SETTING[guilds_version]='8.3'
run
check 'drift: the pool and the version both fail' "${PHP_PROBLEMS[*]}" \
  "ampas wp-cron: $(pool ampas) lets page views run WP-Cron guilds wp-cron: ${WP_CRON_FILE} has no PHP 8.3 line for guilds"

printf '\n%d failed\n' "$FAILURES"
exit "$FAILURES"
