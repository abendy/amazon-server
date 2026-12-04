<?php
/**
 * Draws page-1 previews for PDFs uploaded before the plugin, a batch at a time.
 *
 *   sudo -u www-data php bin/backfill.php [--limit=20]
 *
 * Run it as the web server's user, so the images belong to the same owner as
 * the rest of the uploads, with the site's PHP version. It loads WordPress
 * from the site checkout this copy is installed in, then draws each PDF that
 * has no preview, oldest first, up to the limit. A PDF that already has one is
 * skipped, so running it again picks up where the last run stopped and retries
 * what failed. Prints one line per PDF and a summary.
 * Exit status 0 when every draw in the batch worked, 1 otherwise.
 */

// Command line only. The file sits under the web root, so a web request must
// get nothing from it.
if ( 'cli' !== PHP_SAPI ) {
	if ( function_exists( 'http_response_code' ) ) {
		http_response_code( 404 );
	}
	exit;
}

/** The site's wp-load.php: Bedrock keeps WordPress in web/wp/, above this folder. */
function fyc_pdf_preview_find_wp_load( $dir ) {
	for ( $depth = 0; $depth < 8 && '' !== $dir; $depth++ ) {
		foreach ( array( $dir . '/wp/wp-load.php', $dir . '/wp-load.php' ) as $candidate ) {
			if ( is_file( $candidate ) ) {
				return $candidate;
			}
		}
		$parent = dirname( $dir );
		if ( $parent === $dir ) {
			break;
		}
		$dir = $parent;
	}
	return '';
}

$limit = 20;
foreach ( array_slice( $argv, 1 ) as $arg ) {
	if ( preg_match( '/^--limit=([1-9][0-9]*)$/', $arg, $match ) ) {
		$limit = (int) $match[1];
	} else {
		fwrite( STDERR, "usage: php bin/backfill.php [--limit=N]\n" );
		exit( 2 );
	}
}

$wp_load = fyc_pdf_preview_find_wp_load( dirname( __DIR__ ) );
if ( '' === $wp_load ) {
	fwrite( STDERR, "backfill: no wp-load.php above this plugin\n" );
	exit( 1 );
}
require $wp_load;

if ( ! class_exists( 'Fyc_Pdf_Preview' ) ) {
	fwrite( STDERR, "backfill: the fyc-pdf-preview plugin is not loaded in this site\n" );
	exit( 1 );
}

// PDFs whose metadata holds no preview sizes. Metadata is serialized, so the
// check runs in PHP; a site holds hundreds of PDFs at most.
$ids     = get_posts(
	array(
		'post_type'      => 'attachment',
		'post_mime_type' => 'application/pdf',
		'post_status'    => 'any',
		'posts_per_page' => -1,
		'orderby'        => 'ID',
		'order'          => 'ASC',
		'fields'         => 'ids',
	)
);
$pending = array();
foreach ( $ids as $id ) {
	$metadata = wp_get_attachment_metadata( $id );
	if ( empty( $metadata['sizes'] ) ) {
		$pending[] = (int) $id;
	}
}

$batch  = array_slice( $pending, 0, $limit );
$counts = array();
foreach ( $batch as $id ) {
	$started = microtime( true );
	$result  = Fyc_Pdf_Preview::draw( $id );
	$counts[ $result ] = ( $counts[ $result ] ?? 0 ) + 1;
	printf( "%d\t%s\t%.1fs\t%s\n", $id, $result, microtime( true ) - $started, basename( (string) get_attached_file( $id ) ) );
}

$summary = array();
foreach ( $counts as $result => $count ) {
	$summary[] = $count . ' ' . $result;
}
printf(
	"%d PDFs, %d without a preview, %d in this batch: %s. %d left.\n",
	count( $ids ),
	count( $pending ),
	count( $batch ),
	$summary ? implode( ', ', $summary ) : 'nothing to do',
	count( $pending ) - ( $counts['drawn'] ?? 0 ) - ( $counts['present'] ?? 0 )
);
exit( count( $batch ) === ( $counts['drawn'] ?? 0 ) + ( $counts['present'] ?? 0 ) ? 0 : 1 );
