#!/usr/bin/env bash
# The traffic reports plugin and its weekly email job (infra/observe.sh,
# infra/cron/amazon-observe-weekly, and the traffic reports group in
# infra/converge.sh status). Checks:
#   1. the cron file, rendered the way observe_install_cron renders it
#      (envsubst of AMPAS_PHP_BIN and GUILDS_PHP_BIN only): one line per site,
#      hourly on Mondays and Tuesdays, as www-data, that site's PHP and send
#      script, all output to syslog under amazon-observe-weekly;
#   2. cloud-init.sh sources the installer and calls both steps, after the
#      encode review tool and after the RSVP crons;
#   3. observe_converge copies the plugin into both sites with --delete, owned
#      by the deploy user, and warns for a site with no mu-plugins folder;
#   4. observe_install_cron installs on production only, only with the send
#      script in both sites, each line on its site's PHP version;
#   5. status: current, drifted, and staging (no email job); .env values never
#      reach the output.
# install, rsync's --chown and stat are stubbed. Runs nothing it renders.
# Exit status is the number of failed checks.
set -Eeuo pipefail

TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INFRA_DIR="$(dirname "$TESTS_DIR")"
REPO_DIR="$(dirname "$INFRA_DIR")"
FAILURES=0
CRON_SOURCE="${INFRA_DIR}/cron/amazon-observe-weekly"
PLUGIN_SOURCE="${REPO_DIR}/observe/wp-plugin/fyc-observe"
SUBDIR='web/app/mu-plugins/fyc-observe'

check() {
  local name=$1 actual=$2 expected=$3
  if [[ "$actual" == "$expected" ]]; then
    printf 'ok    %s\n' "$name"
  else
    printf 'FAIL  %s\n      want: %s\n      got:  %s\n' "$name" "$expected" "$actual"
    FAILURES=$((FAILURES + 1))
  fi
}

# job_lines <file>: its lines that are not comments or blank.
job_lines() {
  grep -v '^[[:space:]]*#' "$1" | grep -v '^[[:space:]]*$' || true
}

printf '== cron lines\n'
check 'the cron file exists' "$([[ -f "$CRON_SOURCE" ]] && echo yes || echo no)" 'yes'
rendered="$(AMPAS_PHP_BIN='/usr/bin/php8.3' GUILDS_PHP_BIN='/usr/bin/php8.4' \
  envsubst "\${AMPAS_PHP_BIN} \${GUILDS_PHP_BIN}" < "$CRON_SOURCE" | grep -v '^[[:space:]]*#' | grep -v '^[[:space:]]*$' || true)"
check 'two job lines' "$(printf '%s\n' "$rendered" | grep -c . || true)" '2'
check 'no variable left unrendered' "$(grep -c '\$' <<< "$rendered" || true)" '0'
for site in ampas guilds; do
  line="$(grep -F "/amazon-studios-${site}/" <<< "$rendered" || true)"
  read -r -a f <<< "$line"
  want_php='/usr/bin/php8.4'
  [[ "$site" == ampas ]] && want_php='/usr/bin/php8.3'
  check "${site}: hourly on Mondays and Tuesdays" "${f[0]:-} ${f[1]:-} ${f[2]:-} ${f[3]:-} ${f[4]:-}" '0 * * * 1,2'
  check "${site}: as www-data" "${f[5]:-}" 'www-data'
  check "${site}: its own PHP version" "${f[6]:-}" "$want_php"
  check "${site}: its send script, all output to syslog" "${f[*]:7}" \
    "/var/www/html/amazon-studios-${site}/${SUBDIR}/bin/send-weekly.php 2>&1 | logger -t amazon-observe-weekly"
done
check 'the send script the cron runs is in the plugin' \
  "$([[ -f "${PLUGIN_SOURCE}/bin/send-weekly.php" ]] && echo yes || echo no)" 'yes'

printf '== cloud-init.sh\n'
cloud_init="${INFRA_DIR}/cloud-init.sh"
# shellcheck disable=SC2016  # the line as written in cloud-init.sh
check 'sources infra/observe.sh' "$(grep -cxF 'source "$(dirname "$SCRIPT_SOURCE")/observe.sh"' "$cloud_init")" '1'
check 'installs the plugin after the encode review tool' \
  "$(grep -E '^(encode_review_converge|observe_converge)$' "$cloud_init" | tr '\n' ' ')" \
  'encode_review_converge observe_converge '
check 'installs the email cron after the RSVP crons, before the applied state' \
  "$(grep -E '^(install_reminder_cron|install_confirmation_cron|observe_install_cron|write_applied_state)$' "$cloud_init" | tr '\n' ' ')" \
  'install_reminder_cron install_confirmation_cron observe_install_cron write_applied_state '

# ---- the installer ----------------------------------------------------------

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
AMAZON_SERVER_ROOT="$REPO_DIR"
OWNED=()
own_file() { OWNED+=("$@"); }
INSTALL_CALLS=()
# The stubs below shadow the real commands that observe.sh calls: no root, no
# chown. rsync runs for real, without --chown.
# shellcheck disable=SC2329
install() {
  INSTALL_CALLS+=("$*")
  if [[ "$1" == '-d' ]]; then
    mkdir -p "${!#}"
  else
    cp "${@: -2:1}" "${!#}"
  fi
}
RSYNC_CALLS=()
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
RSVP_PHP_VERSION='8.4'
AMPAS_PHP_VERSION='8.3'
GUILDS_PHP_VERSION='8.4'
# shellcheck source=infra/php-sites.sh
source "${INFRA_DIR}/php-sites.sh"
# shellcheck source=infra/observe.sh
source "${INFRA_DIR}/observe.sh"
OBSERVE_PLUGIN_SITES=("${WORK_DIR}/amazon-studios-ampas" "${WORK_DIR}/amazon-studios-guilds")
OBSERVE_CRON_FILE="${WORK_DIR}/cron.d/amazon-observe-weekly"
mkdir -p "$(dirname "$OBSERVE_CRON_FILE")"

printf '== observe_converge\n'
mkdir -p "${OBSERVE_PLUGIN_SITES[0]}/web/app/mu-plugins"
observe_converge 2> "${WORK_DIR}/converge.err"
check 'a site with no mu-plugins folder warns and gets nothing' \
  "$(cat "${WORK_DIR}/converge.err")" \
  "warning: traffic reports plugin not installed: ${OBSERVE_PLUGIN_SITES[1]}/web/app/mu-plugins is missing"
check 'the other site gets the plugin as checked out' \
  "$(diff -rq "$PLUGIN_SOURCE" "${OBSERVE_PLUGIN_SITES[0]}/${SUBDIR}" > /dev/null 2>&1 && echo same || echo differs)" 'same'
check 'rsync deletes strays, owned by the deploy user, read-only modes' \
  "$(grep -c -- '-a --delete --chown=ubuntu:ubuntu --chmod=D0755,F0644 ' <<< "${RSYNC_CALLS[0]:-}")" '1'
check 'the plugin folder is the deploy user'"'"'s' "${INSTALL_CALLS[0]:-}" \
  "-d -o ubuntu -g ubuntu -m 0755 ${OBSERVE_PLUGIN_SITES[0]}/${SUBDIR}"
mkdir -p "${OBSERVE_PLUGIN_SITES[1]}/web/app/mu-plugins"
printf 'stray\n' > "${OBSERVE_PLUGIN_SITES[0]}/${SUBDIR}/old-file.php"
observe_converge 2> "${WORK_DIR}/converge.err"
check 'a rerun removes a stray file' \
  "$([[ -e "${OBSERVE_PLUGIN_SITES[0]}/${SUBDIR}/old-file.php" ]] && echo kept || echo removed)" 'removed'
check 'a rerun installs both sites, without warnings' \
  "$(diff -rq "$PLUGIN_SOURCE" "${OBSERVE_PLUGIN_SITES[1]}/${SUBDIR}" > /dev/null 2>&1 && echo same || echo differs) $(wc -c < "${WORK_DIR}/converge.err" | tr -d ' ')" 'same 0'

printf '== observe_install_cron\n'
AMAZON_SERVER_ENVIRONMENT='staging'
OWNED=()
observe_install_cron 2> "${WORK_DIR}/cron.err"
check 'staging: warns, installs nothing' \
  "$(cat "${WORK_DIR}/cron.err") $([[ -e "$OBSERVE_CRON_FILE" ]] && echo file || echo none) ${#OWNED[@]}" \
  'warning: traffic report email cron not installed: environment is staging, not production none 0'
AMAZON_SERVER_ENVIRONMENT='production'
command mv "${OBSERVE_PLUGIN_SITES[1]}/${SUBDIR}/bin/send-weekly.php" "${WORK_DIR}/send-weekly.php"
observe_install_cron 2> "${WORK_DIR}/cron.err"
check 'production, a site without the send script: warns, installs nothing' \
  "$(cat "${WORK_DIR}/cron.err") $([[ -e "$OBSERVE_CRON_FILE" ]] && echo file || echo none)" \
  "warning: traffic report email cron not installed: ${OBSERVE_PLUGIN_SITES[1]}/${SUBDIR}/bin/send-weekly.php is missing none"
command mv "${WORK_DIR}/send-weekly.php" "${OBSERVE_PLUGIN_SITES[1]}/${SUBDIR}/bin/send-weekly.php"
observe_install_cron 2> "${WORK_DIR}/cron.err"
check 'production: installed, root 0644, an owned file' \
  "$(wc -c < "${WORK_DIR}/cron.err" | tr -d ' ') $(grep -c -- "-o root -g root -m 0644 .* ${OBSERVE_CRON_FILE}" <<< "${INSTALL_CALLS[*]: -1}") ${OWNED[*]}" \
  "0 1 ${OBSERVE_CRON_FILE}"
check 'production: each line on its site'"'"'s PHP version' \
  "$(job_lines "$OBSERVE_CRON_FILE" | awk '{ print $7 }' | tr '\n' ' ')" '/usr/bin/php8.3 /usr/bin/php8.4 '
check 'production: matches the rendered source' "$(job_lines "$OBSERVE_CRON_FILE")" "$rendered"

# ---- status (infra/converge.sh) ---------------------------------------------

# shellcheck source=infra/converge.sh
source "${INFRA_DIR}/converge.sh"
OB_PLUGIN_SOURCE="$PLUGIN_SOURCE"
OB_PLUGIN_SITES=("${OBSERVE_PLUGIN_SITES[@]}")
OB_CRON_FILE="$OBSERVE_CRON_FILE"
SECRET='abcdEFGHijklMNOPqrstUVWXyz0123456789+/xy'
# shellcheck disable=SC2329
stat() { printf 'root:root 644 900B\n'; }

ALL_OB_LINES=()
reset_ob_state() {
  ALL_OB_LINES+=("${OB_LINES[@]}" "${OB_PROBLEMS[@]}")
  OB_LINES=()
  OB_PROBLEMS=()
  OB_WARNED=0
}

# expect <label> <pattern>: every OB_LINES entry for the label matches the pattern.
expect() {
  local lines line
  lines="$(printf '%s\n' "${OB_LINES[@]}" | grep -E "^  [a-zA-Z]+ +${1} " || true)"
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

expect_counts() {
  if [[ ${#OB_PROBLEMS[@]} -eq "$1" && "$OB_WARNED" -eq "$2" ]]; then
    printf 'ok    %d failed, %d warned\n' "$1" "$2"
  else
    printf 'FAIL  want %d failed %d warned, got %d failed %d warned: %s\n' "$1" "$2" \
      "${#OB_PROBLEMS[@]}" "$OB_WARNED" "${OB_PROBLEMS[*]}"
    FAILURES=$((FAILURES + 1))
  fi
}

for site in "${OB_PLUGIN_SITES[@]}"; do
  printf 'WP_ENV=production\nFYC_OBSERVE_BUCKET=example-reports\nFYC_OBSERVE_REGION=us-west-2\nFYC_OBSERVE_KEY_ID=AKIAEXAMPLEEXAMPLE00\nexport FYC_OBSERVE_SECRET=%s\n' \
    "$SECRET" > "${site}/.env"
done

printf '== status: current\n'
reset_ob_state
run_observe_checks production
expect 'plugin' '^  ok .* amazon-studios-(ampas|guilds): matches the checkout$'
expect 'settings' '^  ok .* amazon-studios-(ampas|guilds): \.env has the 4 key names$'
expect 'email cron' '^  ok .*/amazon-observe-weekly root:root 644 900B$'
expect_counts 0 0

printf '== status: drifted\n'
reset_ob_state
rm -rf "${OB_PLUGIN_SITES[0]:?}/${SUBDIR}"
printf '/* local edit */\n' >> "${OB_PLUGIN_SITES[1]}/${SUBDIR}/assets/observe.css"
printf 'WP_ENV=production\nFYC_OBSERVE_BUCKET=example-reports\n' > "${OB_PLUGIN_SITES[0]}/.env"
rm -f "${OB_PLUGIN_SITES[1]}/.env" "$OB_CRON_FILE"
run_observe_checks production
expect 'plugin' '^  FAIL .* amazon-studios-(ampas: .* missing|guilds: .* differs from the checkout)$'
expect 'settings' '^  WARN .* amazon-studios-(ampas: \.env has no FYC_OBSERVE_REGION FYC_OBSERVE_KEY_ID FYC_OBSERVE_SECRET: the reports are not set up|guilds: .*/\.env missing)$'
expect 'email cron' '^  FAIL .*/amazon-observe-weekly missing: converge installs it once the plugin is in both sites$'
expect_counts 3 2

printf '== status: staging\n'
reset_ob_state
run_observe_checks staging
expect 'email cron' '^  skip .* staging sends no report email$'
check 'staging: the plugin is still checked' "$(printf '%s\n' "${OB_LINES[@]}" | grep -c ' plugin ' || true)" '2'

reset_ob_state
check '.env values never reach the output' \
  "$(printf '%s\n' "${ALL_OB_LINES[@]}" | grep -cF -e "$SECRET" -e 'example-reports' -e 'us-west-2' || true)" '0'

printf '== %d failure(s)\n' "$FAILURES"
exit "$FAILURES"
