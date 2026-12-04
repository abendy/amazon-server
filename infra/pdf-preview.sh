# shellcheck shell=bash
# PDF page previews (pdf-preview/): page 1 of each uploaded PDF, drawn in the
# background after the upload. Sourced by infra/cloud-init.sh, like
# infra/observe.sh.
#
#   pdf_preview_converge  Ghostscript, and the must-use plugin in each
#                         WordPress site, on staging and production
#
# PHP's Imagick extension comes with the other PHP packages
# (infra/php-sites.sh, php_packages). Ubuntu 24.04's ImageMagick policy lets
# Imagick read PDFs through Ghostscript, so no policy file changes.
# infra/converge.sh status reads the installed state back
# (run_pdf_preview_checks).

PDF_PREVIEW_PLUGIN_SITES=(
  /var/www/html/amazon-studios-ampas
  /var/www/html/amazon-studios-guilds
)
PDF_PREVIEW_PLUGIN_SUBDIR='web/app/mu-plugins/fyc-pdf-preview'

# pdf_preview_plugin_source: the plugin folder in this checkout.
pdf_preview_plugin_source() {
  printf '%s/pdf-preview/wp-plugin/fyc-pdf-preview' "$AMAZON_SERVER_ROOT"
}

# pdf_preview_converge: Ghostscript, then the plugin in each site checkout's
# ignored mu-plugins/*/ folder. Like the rest of a checkout the plugin belongs
# to the deploy user; PHP-FPM only reads it. A site deploy checks tracked files
# only, so it leaves the folder in place.
pdf_preview_converge() {
  local site docroot plugin_target
  apt-get install -y ghostscript
  for site in "${PDF_PREVIEW_PLUGIN_SITES[@]}"; do
    docroot="${site}/web/app/mu-plugins"
    if [[ ! -d "$docroot" ]]; then
      printf 'warning: PDF preview plugin not installed: %s is missing\n' "$docroot" >&2
      continue
    fi
    plugin_target="${site}/${PDF_PREVIEW_PLUGIN_SUBDIR}"
    install -d -o ubuntu -g ubuntu -m 0755 "$plugin_target"
    rsync -a --delete --chown=ubuntu:ubuntu --chmod=D0755,F0644 \
      "$(pdf_preview_plugin_source)/" "${plugin_target}/"
  done
}
