<?php
/**
 * Sends the weekly "what moved" email to this site's subscribers.
 *
 *   php bin/send-weekly.php
 *
 * Run by /etc/cron.d/amazon-observe-weekly on production (infra/cron/ in the
 * _server repository), once per site, with the site's PHP version. It loads
 * WordPress from the site checkout this copy is installed in, then:
 *   - sends nothing unless WP_ENV is production;
 *   - reads latest.json fresh from the bucket, and sends nothing when it holds
 *     no report or that week went out already;
 *   - mails each subscriber who can still manage_options, then records the week.
 * Exit status 0 when it sent or had nothing to send, 1 on a failure.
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
function fyc_observe_find_wp_load( $dir ) {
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

$fyc_observe_wp_load = fyc_observe_find_wp_load( dirname( __DIR__ ) );
if ( '' === $fyc_observe_wp_load ) {
	fwrite( STDERR, "send-weekly: failed: no wp-load.php above this plugin\n" );
	exit( 1 );
}

// WordPress reads these on load; a command line run has none.
$_SERVER['REQUEST_METHOD'] = $_SERVER['REQUEST_METHOD'] ?? 'GET';
$_SERVER['REQUEST_URI']    = $_SERVER['REQUEST_URI'] ?? '/';
$_SERVER['SERVER_NAME']    = $_SERVER['SERVER_NAME'] ?? 'localhost';
$_SERVER['HTTP_HOST']      = $_SERVER['HTTP_HOST'] ?? 'localhost';

require $fyc_observe_wp_load;

if ( ! class_exists( 'Fyc_Observe_Mail' ) ) {
	fwrite( STDERR, "send-weekly: failed: the FYC traffic reports plugin did not load\n" );
	exit( 1 );
}

list( $fyc_observe_code, $fyc_observe_lines ) = Fyc_Observe_Mail::run( defined( 'WP_ENV' ) ? WP_ENV : '' );
$fyc_observe_site = (string) wp_parse_url( home_url(), PHP_URL_HOST );
foreach ( $fyc_observe_lines as $fyc_observe_line ) {
	fwrite( $fyc_observe_code ? STDERR : STDOUT, 'send-weekly ' . $fyc_observe_site . ': ' . $fyc_observe_line . "\n" );
}
exit( $fyc_observe_code );
