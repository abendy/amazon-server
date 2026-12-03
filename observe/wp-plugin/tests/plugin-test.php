<?php
/**
 * Checks for the fyc-observe must-use plugin, with WordPress stubbed:
 *   - the Signature Version 4 signer against AWS's published S3 examples;
 *   - which object keys a request may name;
 *   - S3 reads: cached, and a clear state when unset, missing or unreachable;
 *   - the screen and widget refuse users without manage_options, say when the
 *     reports aren't set up, escape what they show, and pass the report to
 *     the sandboxed iframe byte for byte;
 *   - no front-end, REST or admin-ajax route;
 *   - the weekly email: nothing outside production, once per week, skips a
 *     subscriber who lost manage_options, and retries only the missed.
 *
 *   php observe/wp-plugin/tests/plugin-test.php
 *
 * Exit status is the number of failed checks.
 */

define( 'ABSPATH', __DIR__ . '/' );
define( 'HOUR_IN_SECONDS', 3600 );

$GLOBALS['t'] = array(
	'failures'  => 0,
	'requests'  => array(),
	'responses' => array(),
	'transient' => array(),
	'options'   => array(),
	'meta'      => array(),
	'users'     => array(),
	'caps'      => array(),
	'user'      => 0,
	'mail'      => array(),
	'mail_ok'   => array(),
	'hooks'     => array(),
	'admin'     => false,
);

// ---- WordPress stubs ----------------------------------------------------------

class WP_Error {
	private $message;
	public function __construct( $code = '', $message = '' ) {
		$this->message = $message;
	}
	public function get_error_message() {
		return $this->message;
	}
}
class Fyc_Test_Die extends Exception {}

function is_wp_error( $thing ) {
	return $thing instanceof WP_Error;
}
function wp_remote_get( $url, $args ) {
	$GLOBALS['t']['requests'][] = array( $url, $args );
	$next = array_shift( $GLOBALS['t']['responses'] );
	if ( null === $next ) {
		return new WP_Error( 'http', 'no stubbed response' );
	}
	return $next;
}
function wp_remote_retrieve_response_code( $r ) {
	return $r['code'];
}
function wp_remote_retrieve_body( $r ) {
	return $r['body'];
}
function get_transient( $name ) {
	return $GLOBALS['t']['transient'][ $name ] ?? false;
}
function set_transient( $name, $value, $ttl ) {
	$GLOBALS['t']['transient'][ $name ] = $value;
	$GLOBALS['t']['ttl'][ $name ]       = $ttl;
	return true;
}
function sanitize_key( $s ) {
	return preg_replace( '/[^a-z0-9_\-]/', '', strtolower( (string) $s ) );
}
function sanitize_html_class( $s ) {
	return preg_replace( '/[^A-Za-z0-9_-]/', '', (string) $s );
}
function sanitize_text_field( $s ) {
	return trim( strip_tags( (string) $s ) );
}
function wp_unslash( $s ) {
	return $s;
}
function esc_html( $s ) {
	return htmlspecialchars( (string) $s, ENT_QUOTES, 'UTF-8' );
}
function esc_attr( $s ) {
	return htmlspecialchars( (string) $s, ENT_QUOTES, 'UTF-8' );
}
function esc_url( $s ) {
	return htmlspecialchars( (string) $s, ENT_QUOTES, 'UTF-8' );
}
function current_user_can( $cap ) {
	return user_can( $GLOBALS['t']['user'], $cap );
}
function user_can( $user, $cap ) {
	$id = is_object( $user ) ? $user->ID : (int) $user;
	return in_array( $cap, $GLOBALS['t']['caps'][ $id ] ?? array(), true );
}
function wp_die( $message ) {
	throw new Fyc_Test_Die( $message );
}
function get_current_user_id() {
	return $GLOBALS['t']['user'];
}
function get_user_meta( $id, $key, $single ) {
	return $GLOBALS['t']['meta'][ $id ][ $key ] ?? '';
}
function update_user_meta( $id, $key, $value ) {
	$GLOBALS['t']['meta'][ $id ][ $key ] = $value;
}
function delete_user_meta( $id, $key ) {
	unset( $GLOBALS['t']['meta'][ $id ][ $key ] );
}
function add_query_arg( array $args, $url ) {
	return $url . ( false === strpos( $url, '?' ) ? '?' : '&' ) . http_build_query( $args );
}
function admin_url( $path = '' ) {
	return 'https://site.example/wp/wp-admin/' . $path;
}
function plugins_url( $path, $file ) {
	return 'https://site.example/app/mu-plugins/fyc-observe/' . $path;
}
function selected( $a, $b, $echo ) {
	return (string) $a === (string) $b ? ' selected="selected"' : '';
}
function checked( $a, $b, $echo ) {
	return $a === $b ? ' checked="checked"' : '';
}
function wp_nonce_field( $action ) {
	echo '<input type="hidden" name="_wpnonce" value="nonce">';
}
function submit_button( $text ) {
	echo '<button>' . esc_html( $text ) . '</button>';
}
function get_option( $name, $default = false ) {
	return $GLOBALS['t']['options'][ $name ] ?? $default;
}
function update_option( $name, $value, $autoload = null ) {
	$GLOBALS['t']['options'][ $name ] = $value;
}
function get_users( array $args ) {
	$out = array();
	foreach ( $GLOBALS['t']['users'] as $user ) {
		if ( ( $GLOBALS['t']['meta'][ $user->ID ][ $args['meta_key'] ] ?? null ) === $args['meta_value'] ) {
			$out[] = $user;
		}
	}
	return $out;
}
function is_email( $email ) {
	return false !== filter_var( $email, FILTER_VALIDATE_EMAIL );
}
function wp_mail( $to, $subject, $body, $headers ) {
	$GLOBALS['t']['mail'][] = array( $to, $subject, $body );
	return $GLOBALS['t']['mail_ok'][ $to ] ?? true;
}
function get_bloginfo( $what ) {
	return 'Test &amp; Site';
}
function wp_specialchars_decode( $s, $q ) {
	return htmlspecialchars_decode( $s, $q );
}
function add_action( $hook, $callback ) {
	$GLOBALS['t']['hooks'][] = $hook;
}
function is_admin() {
	return $GLOBALS['t']['admin'];
}

// ---- helpers --------------------------------------------------------------------

function check( $name, $ok, $detail = '' ) {
	if ( $ok ) {
		printf( "ok    %s\n", $name );
		return;
	}
	printf( "FAIL  %s%s\n", $name, '' === $detail ? '' : "\n      " . $detail );
	++$GLOBALS['t']['failures'];
}

function output_of( callable $fn ) {
	ob_start();
	try {
		$fn();
	} catch ( Fyc_Test_Die $e ) {
		ob_end_clean();
		return 'DIED: ' . $e->getMessage();
	}
	return ob_get_clean();
}

function set_env( array $values ) {
	foreach ( array( 'FYC_OBSERVE_BUCKET', 'FYC_OBSERVE_REGION', 'FYC_OBSERVE_PREFIX', 'FYC_OBSERVE_KEY_ID', 'FYC_OBSERVE_SECRET' ) as $name ) {
		putenv( isset( $values[ $name ] ) ? $name . '=' . $values[ $name ] : $name );
	}
	Fyc_Observe_Reports::reset();
	$GLOBALS['t']['transient'] = array();
	$GLOBALS['t']['requests']  = array();
	$GLOBALS['t']['responses'] = array();
}

function configured_env() {
	set_env(
		array(
			'FYC_OBSERVE_BUCKET' => 'example-reports',
			'FYC_OBSERVE_REGION' => 'us-west-2',
			'FYC_OBSERVE_KEY_ID' => 'AKIAIOSFODNN7EXAMPLE',
			'FYC_OBSERVE_SECRET' => 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY',
		)
	);
}

function ok_response( $body ) {
	return array( 'code' => 200, 'body' => $body );
}

function latest_json( $week, array $moved, $more = 0, $note = null ) {
	return json_encode(
		array(
			'page'   => array( 'built_at' => '2026-12-07T01:10:00Z', 'observed_until' => '2026-12-06' ),
			'report' => null === $week ? null : array(
				'week'     => $week,
				'title'    => 'Week 49: Nov 30 to Dec 6',
				'html'     => 'reports/' . $week . '.html',
				'built_at' => '2026-12-07T02:05:00Z',
				'moved'    => $moved,
				'more'     => $more,
				'note'     => $note,
			),
		)
	);
}

$plugin = dirname( __DIR__ ) . '/fyc-observe';
require $plugin . '/fyc-observe.php';
$front_hooks = $GLOBALS['t']['hooks'];

// ---- signature ------------------------------------------------------------------

echo "== signature (AWS's S3 Signature Version 4 examples)\n";
$s3 = new Fyc_Observe_S3( 'examplebucket', 'us-east-1', 'AKIAIOSFODNN7EXAMPLE', 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY' );
$h  = $s3->sign( 'GET', 'examplebucket.s3.amazonaws.com', '/test.txt', array(), array( 'range' => 'bytes=0-9' ), '20130524T000000Z' );
check(
	'GET Object signature',
	false !== strpos( $h['authorization'], 'SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41' ),
	$h['authorization']
);
check( 'GET Object credential scope', false !== strpos( $h['authorization'], 'Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request' ), $h['authorization'] );
$h = $s3->sign( 'GET', 'examplebucket.s3.amazonaws.com', '/', array( 'prefix' => 'J', 'max-keys' => '2' ), array(), '20130524T000000Z' );
check(
	'GET Bucket (list objects) signature, query sorted',
	false !== strpos( $h['authorization'], 'Signature=34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7' ),
	$h['authorization']
);
check( 'virtual-hosted endpoint', 'examplebucket.s3.us-east-1.amazonaws.com' === $s3->host() && '/latest.json' === $s3->path( 'latest.json' ) );
$dotted = new Fyc_Observe_S3( 'example.reports', 'us-west-2', 'AKIAIOSFODNN7EXAMPLE', 'x' );
check( 'path style for a dotted bucket', 's3.us-west-2.amazonaws.com' === $dotted->host() && '/example.reports/observe/latest.json' === $dotted->path( 'observe/latest.json' ) );

// ---- keys -----------------------------------------------------------------------

echo "== object keys\n";
foreach ( array( 'latest.html', 'latest.json', 'reports/2026-W49.html', 'reports/2027-W01.html', 'reports/2026-W53.html' ) as $key ) {
	check( 'allowed: ' . $key, Fyc_Observe_Reports::valid_key( $key ) );
}
foreach ( array( '', 'latest.htm', '../latest.html', 'reports/2026-W49.json', 'reports/2026-W54.html', 'reports/2026-W00.html', 'reports/../days/2026-11-30.json', 'days/2026-11-30.json', 'observe/latest.html', 'reports/2026-W49.html?x', "latest.html\n" ) as $key ) {
	check( 'refused: ' . json_encode( $key ), ! Fyc_Observe_Reports::valid_key( $key ) );
}

// ---- reads ----------------------------------------------------------------------

echo "== reads\n";
set_env( array() );
check( 'unset: not configured', ! Fyc_Observe_Reports::configured() );
check( 'unset: fetch makes no request', 'unset' === Fyc_Observe_Reports::fetch( 'latest.html' )['state'] && ! $GLOBALS['t']['requests'] );
set_env( array( 'FYC_OBSERVE_BUCKET' => 'example-reports', 'FYC_OBSERVE_REGION' => 'us-west-2', 'FYC_OBSERVE_KEY_ID' => 'AKIAIOSFODNN7EXAMPLE' ) );
check( 'no secret: not configured', ! Fyc_Observe_Reports::configured() );

configured_env();
$GLOBALS['t']['responses'][] = ok_response( '<p>today</p>' );
$read  = Fyc_Observe_Reports::fetch( 'latest.html' );
$again = Fyc_Observe_Reports::fetch( 'latest.html' );
check( 'ok: body read', 'ok' === $read['state'] && '<p>today</p>' === $read['body'] );
check( 'ok: one request, under the default prefix, signed', 1 === count( $GLOBALS['t']['requests'] )
	&& 'https://example-reports.s3.us-west-2.amazonaws.com/observe/latest.html' === $GLOBALS['t']['requests'][0][0]
	&& isset( $GLOBALS['t']['requests'][0][1]['headers']['authorization'] ), json_encode( $GLOBALS['t']['requests'] ) );
check( 'ok: short timeout, no redirects', $GLOBALS['t']['requests'][0][1]['timeout'] <= 5 && 0 === $GLOBALS['t']['requests'][0][1]['redirection'] );
check( 'ok: cached for an hour', $again === $read && 3600 === reset( $GLOBALS['t']['ttl'] ) );
$GLOBALS['t']['responses'][] = ok_response( '<p>fresh</p>' );
check( 'fresh read skips the cache', '<p>fresh</p>' === Fyc_Observe_Reports::fetch( 'latest.html', true )['body'] );

configured_env();
$GLOBALS['t']['responses'][] = array( 'code' => 404, 'body' => '<Error/>' );
check( 'empty bucket: missing', 'missing' === Fyc_Observe_Reports::fetch( 'latest.html' )['state'] );
$GLOBALS['t']['responses'][] = array( 'code' => 403, 'body' => '<Error/>' );
$read = Fyc_Observe_Reports::fetch( 'latest.json' );
check( 'denied: error names the status', 'error' === $read['state'] && 'S3 answered 403.' === $read['error'] );
configured_env();
$read = Fyc_Observe_Reports::fetch( 'latest.html' );
check( 'unreachable: error, cached five minutes', 'error' === $read['state'] && 'S3 could not be reached.' === $read['error'] && 300 === reset( $GLOBALS['t']['ttl'] ) );
check( 'refused key: no request', 'error' === Fyc_Observe_Reports::fetch( 'days/2026-11-30.json' )['state'] && 1 === count( $GLOBALS['t']['requests'] ) );

configured_env();
putenv( 'FYC_OBSERVE_PREFIX=/fyc/observe' );
Fyc_Observe_Reports::reset();
$GLOBALS['t']['responses'][] = ok_response( '<?xml version="1.0"?><ListBucketResult><IsTruncated>true</IsTruncated><NextContinuationToken>tok/1+</NextContinuationToken><Contents><Key>fyc/observe/reports/2026-W48.html</Key></Contents><Contents><Key>fyc/observe/reports/2026-W48.json</Key></Contents></ListBucketResult>' );
$GLOBALS['t']['responses'][] = ok_response( '<?xml version="1.0"?><ListBucketResult><IsTruncated>false</IsTruncated><Contents><Key>fyc/observe/reports/2026-W50.html</Key></Contents><Contents><Key>fyc/observe/reports/2026-W49.html</Key></Contents><Contents><Key>fyc/observe/reports/notes.html</Key></Contents></ListBucketResult>' );
$weeks = Fyc_Observe_Reports::weeks();
check( 'weeks: html reports only, newest first, across pages', array( '2026-W50', '2026-W49', '2026-W48' ) === $weeks['weeks'], json_encode( $weeks ) );
check( 'weeks: listing under the prefix, then the continuation token', 2 === count( $GLOBALS['t']['requests'] )
	&& 'https://example-reports.s3.us-west-2.amazonaws.com/?list-type=2&prefix=fyc%2Fobserve%2Freports%2F' === $GLOBALS['t']['requests'][0][0]
	&& false !== strpos( $GLOBALS['t']['requests'][1][0], 'continuation-token=tok%2F1%2B' ), json_encode( array_column( $GLOBALS['t']['requests'], 0 ) ) );

// ---- screen and widget ----------------------------------------------------------

echo "== screen and widget\n";
$GLOBALS['t']['caps'] = array( 1 => array( 'manage_options' ), 2 => array( 'edit_posts' ), 3 => array() );
$GLOBALS['t']['user'] = 2;
configured_env();
check( 'screen: refuses an editor', 0 === strpos( output_of( array( 'Fyc_Observe_Admin', 'render' ) ), 'DIED:' ) );
check( 'subscribe: refuses an editor', 0 === strpos( output_of( array( 'Fyc_Observe_Admin', 'handle_subscribe' ) ), 'DIED:' ) && ! isset( $GLOBALS['t']['meta'][2] ) );
check( 'widget: not added for an editor', '' === output_of( array( 'Fyc_Observe_Admin', 'render_widget' ) ) );

$GLOBALS['t']['user'] = 1;
set_env( array() );
check( 'screen: not set up', false !== strpos( output_of( array( 'Fyc_Observe_Admin', 'render' ) ), 'aren\'t set up' ) );
check( 'widget: not set up', false !== strpos( output_of( array( 'Fyc_Observe_Admin', 'render_widget' ) ), 'aren\'t set up' ) );
check( 'screen: not set up makes no request', ! $GLOBALS['t']['requests'] );

configured_env();
$page = '<!doctype html><title>A &amp; B</title><p class="x">&lt;script&gt; "q" \'s\'</p><script>var a = 1 < 2 && "x";</script>';
$GLOBALS['t']['responses'][] = ok_response( '<?xml version="1.0"?><ListBucketResult><IsTruncated>false</IsTruncated></ListBucketResult>' );
$GLOBALS['t']['responses'][] = ok_response( latest_json( null, array() ) );
$GLOBALS['t']['responses'][] = ok_response( $page );
$out = output_of( array( 'Fyc_Observe_Admin', 'render' ) );
preg_match( '/<iframe [^>]*sandbox="([^"]*)"[^>]*srcdoc="([^"]*)"/', $out, $m );
check( 'screen: sandbox allows scripts only', 'allow-scripts' === ( $m[1] ?? null ), $out );
check( 'screen: srcdoc decodes to the report byte for byte', isset( $m[2] ) && html_entity_decode( $m[2], ENT_QUOTES | ENT_HTML5, 'UTF-8' ) === $page );
check( 'screen: report markup never reaches the admin page raw', false === strpos( $out, '<script>' ) && false === strpos( $out, '<p class="x">' ) );

configured_env();
$GLOBALS['t']['responses'][] = ok_response( '<?xml version="1.0"?><ListBucketResult><IsTruncated>false</IsTruncated></ListBucketResult>' );
$GLOBALS['t']['responses'][] = ok_response( latest_json( null, array() ) );
$GLOBALS['t']['responses'][] = array( 'code' => 404, 'body' => '' );
check( 'screen: empty bucket says so', false !== strpos( output_of( array( 'Fyc_Observe_Admin', 'render' ) ), 'No dashboard page has been uploaded yet.' ) );
configured_env();
check( 'screen: unreachable says so', false !== strpos( output_of( array( 'Fyc_Observe_Admin', 'render' ) ), 'S3 could not be reached.' ) );
configured_env();
check( 'widget: unreachable says so', false !== strpos( output_of( array( 'Fyc_Observe_Admin', 'render_widget' ) ), 'couldn&#039;t be loaded: S3 could not be reached.' ) );

configured_env();
$_GET['week'] = '../../etc';
$GLOBALS['t']['responses'][] = ok_response( '<?xml version="1.0"?><ListBucketResult><IsTruncated>false</IsTruncated></ListBucketResult>' );
$GLOBALS['t']['responses'][] = ok_response( latest_json( null, array() ) );
$GLOBALS['t']['responses'][] = ok_response( '<p>today</p>' );
output_of( array( 'Fyc_Observe_Admin', 'render' ) );
check( 'screen: a bad week parameter shows today', '/observe/latest.html' === wp_parse_path_tail( end( $GLOBALS['t']['requests'] )[0] ) );
$_GET['week'] = '2026-W49';
configured_env();
$GLOBALS['t']['responses'][] = ok_response( '<?xml version="1.0"?><ListBucketResult><IsTruncated>false</IsTruncated></ListBucketResult>' );
$GLOBALS['t']['responses'][] = ok_response( latest_json( null, array() ) );
$GLOBALS['t']['responses'][] = ok_response( '<p>w49</p>' );
output_of( array( 'Fyc_Observe_Admin', 'render' ) );
check( 'screen: a week reads its frozen report', '/observe/reports/2026-W49.html' === wp_parse_path_tail( end( $GLOBALS['t']['requests'] )[0] ) );
unset( $_GET['week'] );

function wp_parse_path_tail( $url ) {
	return (string) parse_url( $url, PHP_URL_PATH );
}

configured_env();
$moved = array(
	array( 'kind' => 'drift', 'text' => 'December pace <b>11.1M</b>, was 10.2M' ),
	array( 'kind' => 'status', 'text' => 'Rate rule "login" went from clear to near' ),
	array( 'kind' => 'change', 'text' => 'Meta share 68% to 71%' ),
);
$GLOBALS['t']['responses'][] = ok_response( latest_json( '2026-W49', $moved, 4, 'The code changed between reports.' ) );
$out = output_of( array( 'Fyc_Observe_Admin', 'render_widget' ) );
check( 'widget: title, labels and text', false !== strpos( $out, 'Week 49: Nov 30 to Dec 6' ) && false !== strpos( $out, '>Forecast drift</span> December pace &lt;b&gt;11.1M&lt;/b&gt;, was 10.2M' ) && 3 === substr_count( $out, '<li>' ), $out );
check( 'widget: and N more, the note, the link to the week', false !== strpos( $out, 'and 4 more' ) && false !== strpos( $out, 'The code changed between reports.' ) && false !== strpos( $out, 'page=fyc-observe&amp;week=2026-W49' ), $out );
check( 'widget: nothing raw', false === strpos( $out, '<b>' ) && false === strpos( $out, '"login"' ) );

// ---- routes ---------------------------------------------------------------------

echo "== routes\n";
$source = '';
foreach ( new RecursiveIteratorIterator( new RecursiveDirectoryIterator( $plugin, FilesystemIterator::SKIP_DOTS ) ) as $file ) {
	if ( 'php' === $file->getExtension() ) {
		$source .= file_get_contents( $file->getPathname() );
	}
}
check( 'no REST, admin-ajax, front-end or rewrite hooks', ! preg_match( '/rest_api_init|register_rest_route|wp_ajax_|template_redirect|add_rewrite_rule|add_shortcode|wp_head|the_content|init\'/', $source ) );
check( 'a front-end load registers no hook', ! $front_hooks, json_encode( $front_hooks ) );
$GLOBALS['t']['hooks'] = array();
Fyc_Observe_Admin::boot();
check( 'admin hooks: menu, styles, widget, the switch', array( 'admin_menu', 'admin_enqueue_scripts', 'wp_dashboard_setup', 'admin_post_fyc_observe_subscribe' ) === $GLOBALS['t']['hooks'], json_encode( $GLOBALS['t']['hooks'] ) );
$cli = file_get_contents( $plugin . '/bin/send-weekly.php' );
check( 'send script: refuses anything but php-cli before loading anything', preg_match( '/^<\?php.*?if \( \'cli\' !== PHP_SAPI \) \{.*?exit;\s*\}/s', $cli ) && strpos( $cli, "'cli' !== PHP_SAPI" ) < strpos( $cli, 'require' ) );

// ---- email ----------------------------------------------------------------------

echo "== email\n";
$GLOBALS['t']['users'] = array(
	(object) array( 'ID' => 1, 'user_email' => 'admin-one@example.test' ),
	(object) array( 'ID' => 2, 'user_email' => 'demoted@example.test' ),
	(object) array( 'ID' => 4, 'user_email' => 'admin-two@example.test' ),
	(object) array( 'ID' => 5, 'user_email' => 'never-subscribed@example.test' ),
);
$GLOBALS['t']['caps'] = array( 1 => array( 'manage_options' ), 2 => array( 'edit_posts' ), 4 => array( 'manage_options' ), 5 => array( 'manage_options' ) );
$GLOBALS['t']['meta'] = array();
Fyc_Observe_Mail::set_subscribed( 1, true );
Fyc_Observe_Mail::set_subscribed( 2, true );
Fyc_Observe_Mail::set_subscribed( 4, true );
Fyc_Observe_Mail::set_subscribed( 4, false );
Fyc_Observe_Mail::set_subscribed( 4, true );

configured_env();
foreach ( array( 'staging', 'local', '' ) as $env ) {
	$result = Fyc_Observe_Mail::run( $env );
	check( 'outside production (' . ( '' === $env ? 'unset' : $env ) . '): exit 0, no read, no mail', 0 === $result[0] && ! $GLOBALS['t']['requests'] && ! $GLOBALS['t']['mail'] && 0 === strpos( $result[1][0], 'not sending: WP_ENV' ) );
}
set_env( array() );
$result = Fyc_Observe_Mail::run( 'production' );
check( 'production, not set up: exit 0, no mail', 0 === $result[0] && ! $GLOBALS['t']['mail'] );

configured_env();
$result = Fyc_Observe_Mail::run( 'production' );
check( 'production, S3 unreachable: exit 1, nothing recorded', 1 === $result[0] && ! $GLOBALS['t']['mail'] && ! isset( $GLOBALS['t']['options']['fyc_observe_last_sent'] ) );

configured_env();
$GLOBALS['t']['responses'][] = ok_response( latest_json( null, array() ) );
$result = Fyc_Observe_Mail::run( 'production' );
check( 'production, no report yet: exit 0, no mail', 0 === $result[0] && ! $GLOBALS['t']['mail'] );

// A stale cached latest.json must not decide the send.
configured_env();
$GLOBALS['t']['responses'][] = ok_response( latest_json( '2026-W48', $moved ) );
Fyc_Observe_Reports::latest();
$GLOBALS['t']['mail_ok']     = array( 'admin-two@example.test' => false );
$GLOBALS['t']['responses'][] = ok_response( latest_json( '2026-W49', $moved, 4, 'The code changed between reports.' ) );
$result = Fyc_Observe_Mail::run( 'production' );
$to     = array_column( $GLOBALS['t']['mail'], 0 );
check( 'one mail per current admin subscriber, never the demoted one', array( 'admin-one@example.test', 'admin-two@example.test' ) === $to, json_encode( $to ) );
check( 'a failed send: exit 1, week not recorded, IDs not addresses in output', 1 === $result[0] && ! isset( $GLOBALS['t']['options']['fyc_observe_last_sent'] )
	&& false === strpos( implode( ' ', $result[1] ), '@' ) && false !== strpos( implode( ' ', $result[1] ), 'user ID(s) 4' ), json_encode( $result ) );
check( 'a fresh read at send time', 2 === count( $GLOBALS['t']['requests'] ) );
$mail = $GLOBALS['t']['mail'][0];
check( 'subject: the site and the report title', '[Test & Site] FYC traffic: Week 49: Nov 30 to Dec 6' === $mail[1], $mail[1] );
check( 'body: the moved list, the overflow, the note, the link', false !== strpos( $mail[2], "- Forecast drift: December pace <b>11.1M</b>, was 10.2M\n- Status: Rate rule \"login\" went from clear to near\n- Change: Meta share 68% to 71%\nand 4 more in the full report.\n\nNote: The code changed between reports.\n" )
	&& false !== strpos( $mail[2], 'https://site.example/wp/wp-admin/index.php?page=fyc-observe&week=2026-W49' ), $mail[2] );
check( 'body: no address, no report HTML', false === strpos( $mail[2], '@' ) && false === strpos( $mail[2], '<!doctype' ) );

$GLOBALS['t']['mail']        = array();
$GLOBALS['t']['mail_ok']     = array();
$GLOBALS['t']['responses'][] = ok_response( latest_json( '2026-W49', $moved, 4 ) );
$result = Fyc_Observe_Mail::run( 'production' );
check( 'rerun mails only the missed subscriber, then records the week', array( 'admin-two@example.test' ) === array_column( $GLOBALS['t']['mail'], 0 )
	&& 0 === $result[0] && '2026-W49' === $GLOBALS['t']['options']['fyc_observe_last_sent'], json_encode( $result ) );

$GLOBALS['t']['mail']        = array();
$GLOBALS['t']['responses'][] = ok_response( latest_json( '2026-W49', $moved, 4 ) );
$result = Fyc_Observe_Mail::run( 'production' );
check( 'same week again: nothing sent', 0 === $result[0] && ! $GLOBALS['t']['mail'] && 'not sending: 2026-W49 is not after 2026-W49, the last week sent' === $result[1][0], json_encode( $result ) );

$GLOBALS['t']['responses'][] = ok_response( latest_json( '2026-W48', $moved, 4 ) );
$result = Fyc_Observe_Mail::run( 'production' );
check( 'an older week (a backfill): nothing sent', 0 === $result[0] && ! $GLOBALS['t']['mail'] && '2026-W49' === $GLOBALS['t']['options']['fyc_observe_last_sent'], json_encode( $result ) );

$GLOBALS['t']['caps'][4]     = array( 'edit_posts' );
$GLOBALS['t']['responses'][] = ok_response( latest_json( '2026-W50', array() ) );
$result = Fyc_Observe_Mail::run( 'production' );
check( 'next week: an admin demoted since is skipped', array( 'admin-one@example.test' ) === array_column( $GLOBALS['t']['mail'], 0 ) && 0 === $result[0] );
check( 'next week: an empty list says nothing moved', false !== strpos( $GLOBALS['t']['mail'][0][2], 'Nothing moved past its threshold this week.' ) );

$GLOBALS['t']['mail']                       = array();
$GLOBALS['t']['options']['fyc_observe_last_sent'] = '2026-W52';
$GLOBALS['t']['responses'][]                = ok_response( latest_json( '2027-W01', array() ) );
$result = Fyc_Observe_Mail::run( 'production' );
check( 'a new year sorts after the old one', array( 'admin-one@example.test' ) === array_column( $GLOBALS['t']['mail'], 0 ) && 0 === $result[0], json_encode( $result ) );

printf( "== %d failure(s)\n", $GLOBALS['t']['failures'] );
exit( min( 255, $GLOBALS['t']['failures'] ) );
