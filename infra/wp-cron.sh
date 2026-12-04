# shellcheck shell=bash
# WordPress scheduled events from a host cron. Sourced by infra/cloud-init.sh,
# like infra/observe.sh.
#
#   wp_cron_converge  /etc/cron.d/amazon-wp-cron, on staging and production
#
# Each WordPress site's PHP-FPM pool sets DISABLE_WP_CRON (php_write_pool in
# infra/php-sites.sh), so page views no longer run WP-Cron. infra/converge.sh
# status checks both halves (check_php_wp_cron).

WP_CRON_FILE='/etc/cron.d/amazon-wp-cron'

# wp_cron_converge: one line per site, each with that site's PHP version.
wp_cron_converge() {
  local cron_source="${AMAZON_SERVER_ROOT}/infra/cron/amazon-wp-cron"
  local rendered_cron
  rendered_cron="$(mktemp)"
  AMPAS_PHP_BIN="/usr/bin/php$(php_site_version ampas)" \
    GUILDS_PHP_BIN="/usr/bin/php$(php_site_version guilds)" \
    envsubst "\${AMPAS_PHP_BIN} \${GUILDS_PHP_BIN}" < "$cron_source" > "$rendered_cron"
  install -o root -g root -m 0644 "$rendered_cron" "$WP_CRON_FILE"
  rm -f "$rendered_cron"
  own_file "$WP_CRON_FILE"
}
