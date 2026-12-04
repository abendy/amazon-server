#!/usr/bin/env bash
# PDF page previews (infra/pdf-preview.sh, the imagick PHP package, and the
# PDF previews group in infra/converge.sh status). Checks:
#   1. PHP's package list carries imagick for every configured version;
#   2. cloud-init.sh sources the installer and calls it after observe;
#   3. pdf_preview_converge installs Ghostscript, copies the plugin into both
#      sites with --delete, owned by the deploy user, and warns for a site with
#      no mu-plugins folder;
#   4. status: current, then a missing or changed plugin, no Ghostscript, and
#      a site PHP without imagick or without PDF support each fail.
# apt-get, install, rsync's --chown, gs and the PHP binaries are stubbed.
# Exit status is the number of failed checks.
set -Eeuo pipefail

TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INFRA_DIR="$(dirname "$TESTS_DIR")"
REPO_DIR="$(dirname "$INFRA_DIR")"
FAILURES=0
PLUGIN_SOURCE="${REPO_DIR}/pdf-preview/wp-plugin/fyc-pdf-preview"
SUBDIR='web/app/mu-plugins/fyc-pdf-preview'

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
RSVP_PHP_VERSION='8.4'
AMPAS_PHP_VERSION='8.3'
GUILDS_PHP_VERSION='8.4'
PHP_CLI_VERSION='8.4'
# shellcheck source=infra/php-sites.sh
source "${INFRA_DIR}/php-sites.sh"

printf '== packages\n'
check 'imagick for each configured version' \
  "$(php_install_versions | while IFS= read -r v; do php_packages "$v"; done | grep -c -- '-imagick$')" \
  "$(php_install_versions | wc -l | tr -d ' ')"

printf '== cloud-init.sh\n'
cloud_init="${INFRA_DIR}/cloud-init.sh"
# shellcheck disable=SC2016  # the line as written in cloud-init.sh
check 'sources infra/pdf-preview.sh' \
  "$(grep -cxF 'source "$(dirname "$SCRIPT_SOURCE")/pdf-preview.sh"' "$cloud_init")" '1'
check 'installs after the traffic reports plugin' \
  "$(grep -E '^(observe_converge|pdf_preview_converge)$' "$cloud_init" | tr '\n' ' ')" \
  'observe_converge pdf_preview_converge '

# ---- the installer ----------------------------------------------------------

APT_CALLS=()
INSTALL_CALLS=()
RSYNC_CALLS=()
# The stubs below shadow the real commands that pdf-preview.sh calls: no root,
# no chown, no apt. rsync runs for real, without --chown.
# shellcheck disable=SC2329
apt-get() { APT_CALLS+=("$*"); }
# shellcheck disable=SC2329
install() {
  INSTALL_CALLS+=("$*")
  mkdir -p "${!#}"
}
# shellcheck disable=SC2329
rsync() {
  local arg
  local -a args=()
  RSYNC_CALLS+=("$*")
  for arg in "$@"; do
    [[ "$arg" == --chown=* ]] || args+=("$arg")
  done
  command rsync "${args[@]}"
}
# shellcheck source=infra/pdf-preview.sh
source "${INFRA_DIR}/pdf-preview.sh"
PDF_PREVIEW_PLUGIN_SITES=("${WORK_DIR}/amazon-studios-ampas" "${WORK_DIR}/amazon-studios-guilds")

printf '== pdf_preview_converge\n'
mkdir -p "${PDF_PREVIEW_PLUGIN_SITES[0]}/web/app/mu-plugins"
pdf_preview_converge 2> "${WORK_DIR}/converge.err"
check 'installs Ghostscript' "${APT_CALLS[*]}" 'install -y ghostscript'
check 'a site with no mu-plugins folder warns and gets nothing' \
  "$(cat "${WORK_DIR}/converge.err")" \
  "warning: PDF preview plugin not installed: ${PDF_PREVIEW_PLUGIN_SITES[1]}/web/app/mu-plugins is missing"
check 'the other site gets the plugin as checked out' \
  "$(diff -rq "$PLUGIN_SOURCE" "${PDF_PREVIEW_PLUGIN_SITES[0]}/${SUBDIR}" > /dev/null 2>&1 && echo same || echo differs)" 'same'
check 'rsync deletes strays, owned by the deploy user, read-only modes' \
  "$(grep -c -- '-a --delete --chown=ubuntu:ubuntu --chmod=D0755,F0644 ' <<< "${RSYNC_CALLS[0]:-}")" '1'
check 'the plugin folder is the deploy user'"'"'s' "${INSTALL_CALLS[0]:-}" \
  "-d -o ubuntu -g ubuntu -m 0755 ${PDF_PREVIEW_PLUGIN_SITES[0]}/${SUBDIR}"
mkdir -p "${PDF_PREVIEW_PLUGIN_SITES[1]}/web/app/mu-plugins"
printf 'stray\n' > "${PDF_PREVIEW_PLUGIN_SITES[0]}/${SUBDIR}/old-file.php"
pdf_preview_converge 2> "${WORK_DIR}/converge.err"
check 'a rerun removes a stray file' \
  "$([[ -e "${PDF_PREVIEW_PLUGIN_SITES[0]}/${SUBDIR}/old-file.php" ]] && echo kept || echo removed)" 'removed'
check 'a rerun installs both sites, without warnings' \
  "$(diff -rq "$PLUGIN_SOURCE" "${PDF_PREVIEW_PLUGIN_SITES[1]}/${SUBDIR}" > /dev/null 2>&1 && echo same || echo differs) $(wc -c < "${WORK_DIR}/converge.err" | tr -d ' ')" 'same 0'

# ---- status (infra/converge.sh) ---------------------------------------------

# shellcheck source=infra/converge.sh
source "${INFRA_DIR}/converge.sh"
AMPAS_ROOT="${PDF_PREVIEW_PLUGIN_SITES[0]}"
GUILDS_ROOT="${PDF_PREVIEW_PLUGIN_SITES[1]}"
PP_PLUGIN_SOURCE="$PLUGIN_SOURCE"
PP_PHP_BIN_DIR="${WORK_DIR}/bin"
mkdir -p "$PP_PHP_BIN_DIR"
declare -gA PHP_SETTING=([ampas_version]='8.3' [guilds_version]='8.4')
GS_VERSION='10.02.1'
# shellcheck disable=SC2329
gs() { [[ -n "$GS_VERSION" ]] && printf '%s\n' "$GS_VERSION"; }

# php_stub <version> <imagick|none|nopdf>: a PHP binary whose -r checks answer
# as that install would.
php_stub() {
  local state=$2
  cat > "${PP_PHP_BIN_DIR}/php$1" <<STUB
#!/usr/bin/env bash
case "\$2" in
  *extension_loaded*) [[ "${state}" != none ]] ;;
  *queryFormats*) [[ "${state}" == imagick ]] ;;
esac
STUB
  chmod 0755 "${PP_PHP_BIN_DIR}/php$1"
}

run() {
  PP_LINES=()
  PP_PROBLEMS=()
  run_pdf_preview_checks
}

# expect <label> <pattern>: every PP_LINES entry for the label matches.
expect() {
  local lines line
  lines="$(printf '%s\n' "${PP_LINES[@]}" | grep -E "^  [a-zA-Z]+ +${1} " || true)"
  if [[ -z "$lines" ]]; then
    printf 'FAIL  %s: want /%s/, got nothing\n' "$1" "$2"
    FAILURES=$((FAILURES + 1))
    return
  fi
  while IFS= read -r line; do
    if [[ "$line" =~ $2 ]]; then
      printf 'ok    %s\n' "$line"
    else
      printf 'FAIL  %s: want /%s/, got: %s\n' "$1" "$2" "$line"
      FAILURES=$((FAILURES + 1))
    fi
  done <<< "$lines"
}

printf '== status: current\n'
php_stub 8.3 imagick
php_stub 8.4 imagick
run
expect plugin '^  ok .* (ampas|guilds): matches the checkout$'
expect ghostscript '^  ok .* 10\.02\.1$'
expect imagick '^  ok .* (ampas: PHP 8\.3|guilds: PHP 8\.4) reads PDF$'
check 'no problems' "${#PP_PROBLEMS[@]}" '0'

printf '== status: drift\n'
printf 'changed\n' >> "${GUILDS_ROOT}/${SUBDIR}/fyc-pdf-preview.php"
rm -rf "${AMPAS_ROOT:?}/${SUBDIR}"
GS_VERSION=''
php_stub 8.3 none
php_stub 8.4 nopdf
run
expect plugin '^  FAIL .* (ampas: .* missing|guilds: .* differs from the checkout)$'
expect ghostscript '^  FAIL .* not installed$'
expect imagick '^  FAIL .* (ampas: PHP 8\.3 has no imagick extension|guilds: PHP 8\.4 imagick cannot read PDF)$'
check 'five problems' "${#PP_PROBLEMS[@]}" '5'
PHP_SETTING[guilds_version]=''
run
expect imagick "^  (ok|FAIL) .* (ampas: PHP 8\.3 has no imagick extension|guilds: no PHP binary for version '')$"

printf '\n%d failed\n' "$FAILURES"
exit "$FAILURES"
