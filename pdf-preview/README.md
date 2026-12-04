# PDF page previews

A must-use WordPress plugin that draws page 1 of each uploaded PDF as an image after the upload
finishes. The AMPAS and Guilds themes show that image on an In Depth Read tile, so a title page
never downloads the PDF or the PDF viewer. Only opening Read does.

## How it works

1. An editor uploads or replaces a PDF. WordPress core would draw the page images inside that
   request; the plugin turns that step off, so the upload returns at once.
2. The upload queues a one-off WP-Cron job for that PDF (`fyc_pdf_preview_draw`).
3. The job runs core's own step: Imagick reads page 1 through Ghostscript and saves the
   `-pdf.jpg` images beside the PDF, in the sizes `thumbnail`, `medium`, `medium_large` and
   `large`. The 768 px `medium_large` image is the one the tiles use. A failed draw retries
   after 10 minutes, up to 3 attempts, and logs each give-up to the PHP error log.
4. Saving the images updates the attachment's metadata, which clears the themes' titles cache.
   The next page build carries the image.

On staging and production a host cron runs WP-Cron every minute
([`infra/README.md`](../infra/README.md), "WordPress scheduled events"), so the images exist
within a minute of the upload. Locally, WP-Cron still runs on page views. Until the job runs, a
tile shows the item's cover, or a blank page when there is none.

## Install

Converge installs it on staging and production ([`infra/README.md`](../infra/README.md),
"PDF page previews"), with Ghostscript and PHP's `imagick` extension. The local Docker images
in the theme repositories carry both too; mount `wp-plugin/fyc-pdf-preview/` into a site's
`web/app/mu-plugins/` to run it locally.

## Backfill

PDFs uploaded before the plugin have no page image. Draw them once per site, as the web
server's user, with the site's PHP:

```bash
sudo -u www-data php /var/www/html/amazon-studios-guilds/web/app/mu-plugins/fyc-pdf-preview/bin/backfill.php --limit=20
sudo -u www-data php /var/www/html/amazon-studios-ampas/web/app/mu-plugins/fyc-pdf-preview/bin/backfill.php --limit=20
```

Each run draws up to `--limit` PDFs (default 20) and prints one line per PDF and a summary with
how many are left. Run it again until none are left. A PDF that already has its images is
skipped, so a rerun also retries what failed. Each draw takes well under a second.

## Check

```bash
sudo amazon-server-converge status
```

The `PDF previews` group shows the plugin in both sites, Ghostscript's version, and each site's
PHP reading PDF. To see one PDF's images, open it in Media: the library shows page 1 as its
thumbnail.
