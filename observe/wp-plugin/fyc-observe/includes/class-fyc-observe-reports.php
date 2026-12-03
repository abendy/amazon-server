<?php
/**
 * The reports in the private bucket: settings from the site's .env, the
 * object keys a request may name, and cached reads.
 *
 * The bucket holds, under the prefix (default observe/):
 *   latest.html            today's dashboard page, self-contained
 *   latest.json            {"page": {...}, "report": null | {"week", "title", "html",
 *                          "built_at", "moved": [{"kind", "text"}], "more", "note"}}
 *   reports/YYYY-Www.html  one frozen report per ISO week (and its .json)
 */

defined( 'ABSPATH' ) || exit;

class Fyc_Observe_Reports {

	const CACHE_TTL      = HOUR_IN_SECONDS;
	const FAIL_CACHE_TTL = 300;
	const REPORTS_DIR    = 'reports/';
	const WEEK_PATTERN   = '/^[0-9]{4}-W(0[1-9]|[1-4][0-9]|5[0-3])$/';

	/** The .env names read, in the order the setup notes list them. */
	const ENV_KEYS = array( 'FYC_OBSERVE_BUCKET', 'FYC_OBSERVE_REGION', 'FYC_OBSERVE_KEY_ID', 'FYC_OBSERVE_SECRET' );

	/** @var array|null|false false until read */
	private static $settings = false;

	/** One setting from the environment Bedrock loaded from .env. */
	private static function env( $name ) {
		$value = function_exists( 'Env\\env' ) ? \Env\env( $name ) : getenv( $name );
		return is_string( $value ) ? trim( $value ) : '';
	}

	/**
	 * array( bucket, region, prefix, key_id, secret ), or null when any is
	 * missing or malformed: the reports are not set up on this site.
	 */
	public static function settings() {
		if ( false !== self::$settings ) {
			return self::$settings;
		}
		$bucket = self::env( 'FYC_OBSERVE_BUCKET' );
		$region = self::env( 'FYC_OBSERVE_REGION' );
		$prefix = self::env( 'FYC_OBSERVE_PREFIX' );
		$key_id = self::env( 'FYC_OBSERVE_KEY_ID' );
		$secret = self::env( 'FYC_OBSERVE_SECRET' );
		$prefix = '' === $prefix ? 'observe/' : trim( $prefix, '/' ) . '/';

		$valid = preg_match( '/^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/', $bucket )
			&& preg_match( '/^[a-z]{2}(-[a-z]+)+-[0-9]$/', $region )
			&& preg_match( '#^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*/$#', $prefix )
			&& preg_match( '/^[A-Z0-9]{16,128}$/', $key_id )
			&& '' !== $secret;

		self::$settings = $valid ? compact( 'bucket', 'region', 'prefix', 'key_id', 'secret' ) : null;
		return self::$settings;
	}

	public static function configured() {
		return null !== self::settings();
	}

	/** Forget the settings read; for tests. */
	public static function reset() {
		self::$settings = false;
	}

	/**
	 * Whether an object key, relative to the prefix, is one a screen may
	 * read. Nothing else in the bucket is reachable from a request.
	 */
	public static function valid_key( $key ) {
		$key = (string) $key;
		if ( 'latest.html' === $key || 'latest.json' === $key ) {
			return true;
		}
		return 1 === preg_match( '#^reports/([0-9]{4}-W[0-9]{2})\.html$#', $key, $match )
			&& 1 === preg_match( self::WEEK_PATTERN, $match[1] );
	}

	public static function valid_week( $week ) {
		return is_string( $week ) && 1 === preg_match( self::WEEK_PATTERN, $week );
	}

	public static function week_key( $week ) {
		return self::valid_week( $week ) ? self::REPORTS_DIR . $week . '.html' : '';
	}

	private static function client( array $settings ) {
		return new Fyc_Observe_S3( $settings['bucket'], $settings['region'], $settings['key_id'], $settings['secret'] );
	}

	private static function cache_name( array $settings, $key ) {
		return 'fyc_observe_' . md5( $settings['bucket'] . '|' . $settings['prefix'] . '|' . $key );
	}

	/**
	 * One report object. Returns array( 'state' => ok|missing|error|unset,
	 * 'body' => string, 'error' => string ). A good read is cached for an
	 * hour; a failed one for five minutes, so a down bucket is not asked again
	 * on every page load. $fresh skips the cache (the weekly email).
	 */
	public static function fetch( $key, $fresh = false ) {
		$settings = self::settings();
		if ( ! $settings ) {
			return array( 'state' => 'unset', 'body' => '', 'error' => '' );
		}
		if ( ! self::valid_key( $key ) ) {
			return array( 'state' => 'error', 'body' => '', 'error' => 'That report name is not allowed.' );
		}
		$cache = self::cache_name( $settings, $key );
		if ( ! $fresh ) {
			$cached = get_transient( $cache );
			if ( is_array( $cached ) && isset( $cached['state'] ) ) {
				return $cached;
			}
		}
		$response = self::client( $settings )->get_object( $settings['prefix'] . $key );
		if ( is_wp_error( $response ) ) {
			$result = array( 'state' => 'error', 'body' => '', 'error' => 'S3 could not be reached.' );
		} elseif ( 200 === $response['status'] ) {
			$result = array( 'state' => 'ok', 'body' => $response['body'], 'error' => '' );
		} elseif ( 404 === $response['status'] ) {
			$result = array( 'state' => 'missing', 'body' => '', 'error' => '' );
		} else {
			$result = array( 'state' => 'error', 'body' => '', 'error' => sprintf( 'S3 answered %d.', $response['status'] ) );
		}
		set_transient( $cache, $result, 'ok' === $result['state'] ? self::CACHE_TTL : self::FAIL_CACHE_TTL );
		return $result;
	}

	/**
	 * latest.json, decoded and checked. Returns array( 'state', 'error',
	 * 'page' => array, 'report' => array|null ); the report's fields are
	 * normalised so callers only escape them.
	 */
	public static function latest( $fresh = false ) {
		$read = self::fetch( 'latest.json', $fresh );
		$out  = array(
			'state'  => $read['state'],
			'error'  => $read['error'],
			'page'   => array(),
			'report' => null,
		);
		if ( 'ok' !== $read['state'] ) {
			return $out;
		}
		$data = json_decode( $read['body'], true );
		if ( ! is_array( $data ) ) {
			$out['state'] = 'error';
			$out['error'] = 'latest.json could not be read.';
			return $out;
		}
		$out['page']   = is_array( $data['page'] ?? null ) ? $data['page'] : array();
		$out['report'] = self::normalise_report( $data['report'] ?? null );
		return $out;
	}

	private static function normalise_report( $report ) {
		if ( ! is_array( $report ) || ! self::valid_week( $report['week'] ?? null ) ) {
			return null;
		}
		$moved = array();
		foreach ( is_array( $report['moved'] ?? null ) ? $report['moved'] : array() as $item ) {
			if ( ! is_array( $item ) || ! is_string( $item['text'] ?? null ) || '' === trim( $item['text'] ) ) {
				continue;
			}
			$moved[] = array(
				'kind' => is_string( $item['kind'] ?? null ) ? $item['kind'] : '',
				'text' => trim( preg_replace( '/\s+/', ' ', $item['text'] ) ),
			);
		}
		$note = is_string( $report['note'] ?? null ) ? trim( preg_replace( '/\s+/', ' ', $report['note'] ) ) : '';
		return array(
			'week'     => $report['week'],
			'title'    => is_string( $report['title'] ?? null ) && '' !== trim( $report['title'] ) ? trim( $report['title'] ) : $report['week'],
			'built_at' => is_string( $report['built_at'] ?? null ) ? $report['built_at'] : '',
			'moved'    => array_slice( $moved, 0, 5 ),
			'more'     => max( 0, (int) ( $report['more'] ?? 0 ) ) + max( 0, count( $moved ) - 5 ),
			'note'     => $note,
		);
	}

	/** A move's kind as a short label. */
	public static function kind_label( $kind ) {
		$labels = array(
			'change'   => 'Change',
			'drift'    => 'Forecast drift',
			'restated' => 'Restated',
			'status'   => 'Status',
		);
		return $labels[ $kind ] ?? ( '' === $kind ? 'Moved' : ucfirst( sanitize_key( $kind ) ) );
	}

	/**
	 * The weeks with a report, newest first. Returns array( 'state', 'error',
	 * 'weeks' => string[] ). Cached like fetch().
	 */
	public static function weeks() {
		$settings = self::settings();
		if ( ! $settings ) {
			return array( 'state' => 'unset', 'error' => '', 'weeks' => array() );
		}
		$cache  = self::cache_name( $settings, 'list:' . self::REPORTS_DIR );
		$cached = get_transient( $cache );
		if ( is_array( $cached ) && isset( $cached['weeks'] ) ) {
			return $cached;
		}
		$keys = self::client( $settings )->list_keys( $settings['prefix'] . self::REPORTS_DIR );
		if ( is_wp_error( $keys ) ) {
			$result = array( 'state' => 'error', 'error' => $keys->get_error_message(), 'weeks' => array() );
		} else {
			$weeks = array();
			foreach ( $keys as $key ) {
				$relative = substr( $key, strlen( $settings['prefix'] ) );
				if ( 0 === strpos( $key, $settings['prefix'] ) && 0 === strpos( $relative, self::REPORTS_DIR ) && self::valid_key( $relative ) ) {
					$weeks[] = substr( $relative, strlen( self::REPORTS_DIR ), -5 );
				}
			}
			$weeks = array_values( array_unique( $weeks ) );
			rsort( $weeks, SORT_STRING );
			$result = array( 'state' => 'ok', 'error' => '', 'weeks' => $weeks );
		}
		set_transient( $cache, $result, 'ok' === $result['state'] ? self::CACHE_TTL : self::FAIL_CACHE_TTL );
		return $result;
	}
}
