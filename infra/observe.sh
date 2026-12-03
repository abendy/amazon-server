# shellcheck shell=bash
# The FYC traffic reports plugin (Dashboard → FYC traffic) and its weekly
# email job. Sourced by infra/cloud-init.sh, like infra/encode-review.sh.
#
#   observe_converge      the must-use plugin in each WordPress site, on
#                         staging and production
#   observe_install_cron  production only: /etc/cron.d/amazon-observe-weekly,
#                         the Monday "what moved" email
#
# infra/converge.sh status reads the installed state back (run_observe_checks).
# The plugin reads its bucket and key from each site's .env (FYC_OBSERVE_*;
# infra/iam/observability-reports.md). See observe/wp-plugin/.

OBSERVE_PLUGIN_SITES=(
  /var/www/html/amazon-studios-ampas
  /var/www/html/amazon-studios-guilds
)
OBSERVE_PLUGIN_SUBDIR='web/app/mu-plugins/fyc-observe'
OBSERVE_SEND_SCRIPT='bin/send-weekly.php'
OBSERVE_CRON_FILE='/etc/cron.d/amazon-observe-weekly'

# observe_plugin_source: the plugin folder in this checkout.
observe_plugin_source() {
  printf '%s/observe/wp-plugin/fyc-observe' "$AMAZON_SERVER_ROOT"
}

# observe_converge: the must-use plugin in each site checkout's ignored
# mu-plugins/*/ folder. Like the rest of a checkout it belongs to the deploy
# user; PHP-FPM only reads it. A site deploy checks tracked files only, so it
# leaves the folder in place.
observe_converge() {
  local site docroot plugin_target
  for site in "${OBSERVE_PLUGIN_SITES[@]}"; do
    docroot="${site}/web/app/mu-plugins"
    if [[ ! -d "$docroot" ]]; then
      printf 'warning: traffic reports plugin not installed: %s is missing\n' "$docroot" >&2
      continue
    fi
    plugin_target="${site}/${OBSERVE_PLUGIN_SUBDIR}"
    install -d -o ubuntu -g ubuntu -m 0755 "$plugin_target"
    rsync -a --delete --chown=ubuntu:ubuntu --chmod=D0755,F0644 \
      "$(observe_plugin_source)/" "${plugin_target}/"
  done
}

# observe_install_cron: the weekly email mails site administrators, so it runs
# on production only, and only once the send script is in both site
# checkouts. Otherwise the run warns and leaves any existing file as it is.
# Each site's line runs that site's PHP version.
observe_install_cron() {
  local cron_source="${AMAZON_SERVER_ROOT}/infra/cron/amazon-observe-weekly"
  local site script rendered_cron
  if [[ "$AMAZON_SERVER_ENVIRONMENT" != 'production' ]]; then
    printf 'warning: traffic report email cron not installed: environment is %s, not production\n' \
      "$AMAZON_SERVER_ENVIRONMENT" >&2
    return 0
  fi
  for site in "${OBSERVE_PLUGIN_SITES[@]}"; do
    script="${site}/${OBSERVE_PLUGIN_SUBDIR}/${OBSERVE_SEND_SCRIPT}"
    if [[ ! -f "$script" ]]; then
      printf 'warning: traffic report email cron not installed: %s is missing\n' "$script" >&2
      return 0
    fi
  done
  rendered_cron="$(mktemp)"
  AMPAS_PHP_BIN="/usr/bin/php$(php_site_version ampas)" \
    GUILDS_PHP_BIN="/usr/bin/php$(php_site_version guilds)" \
    envsubst "\${AMPAS_PHP_BIN} \${GUILDS_PHP_BIN}" < "$cron_source" > "$rendered_cron"
  install -o root -g root -m 0644 "$rendered_cron" "$OBSERVE_CRON_FILE"
  rm -f "$rendered_cron"
  own_file "$OBSERVE_CRON_FILE"
}
