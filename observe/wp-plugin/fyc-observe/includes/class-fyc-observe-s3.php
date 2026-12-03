<?php
/**
 * A minimal S3 reader: GetObject and ListObjectsV2, signed with AWS Signature
 * Version 4, over wp_remote_get. No SDK. It only reads, and only what
 * Fyc_Observe_Reports asks for.
 */

defined( 'ABSPATH' ) || exit;

class Fyc_Observe_S3 {

	const SERVICE    = 's3';
	const ALGORITHM  = 'AWS4-HMAC-SHA256';
	const EMPTY_HASH = 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855';
	const TIMEOUT    = 5;
	// latest.html is a few hundred KB; anything far past that is not a report.
	const MAX_BYTES = 8388608;

	/** @var string */
	private $bucket;
	/** @var string */
	private $region;
	/** @var string */
	private $key_id;
	/** @var string */
	private $secret;

	public function __construct( $bucket, $region, $key_id, $secret ) {
		$this->bucket = (string) $bucket;
		$this->region = (string) $region;
		$this->key_id = (string) $key_id;
		$this->secret = (string) $secret;
	}

	/**
	 * Bucket names with dots break the wildcard TLS certificate of the
	 * virtual-hosted endpoint, so those use path style.
	 */
	public function path_style() {
		return false !== strpos( $this->bucket, '.' );
	}

	public function host() {
		$regional = 's3.' . $this->region . '.amazonaws.com';
		return $this->path_style() ? $regional : $this->bucket . '.' . $regional;
	}

	/** The request path for an object key ('' for the bucket itself). */
	public function path( $key ) {
		$path = '/' . ltrim( (string) $key, '/' );
		return $this->path_style() ? '/' . $this->bucket . ( '/' === $path ? '/' : $path ) : $path;
	}

	/**
	 * GetObject. Returns array( 'status' => int, 'body' => string ) or a WP_Error
	 * when the request never got an answer.
	 */
	public function get_object( $key ) {
		return $this->request( $this->path( $key ), array() );
	}

	/**
	 * ListObjectsV2 under a prefix, every page. Returns the keys, or a WP_Error.
	 */
	public function list_keys( $prefix, $max_pages = 10 ) {
		$keys  = array();
		$token = '';
		for ( $page = 0; $page < $max_pages; $page++ ) {
			$query = array(
				'list-type' => '2',
				'prefix'    => (string) $prefix,
			);
			if ( '' !== $token ) {
				$query['continuation-token'] = $token;
			}
			$response = $this->request( $this->path( '' ), $query );
			if ( is_wp_error( $response ) ) {
				return $response;
			}
			if ( 200 !== $response['status'] ) {
				return new WP_Error( 'fyc_observe_s3_status', sprintf( 'S3 answered %d to the report listing.', $response['status'] ) );
			}
			$xml = self::parse_xml( $response['body'] );
			if ( ! $xml ) {
				return new WP_Error( 'fyc_observe_s3_xml', 'S3 sent a report listing that could not be read.' );
			}
			foreach ( $xml->Contents as $item ) { // phpcs:ignore WordPress.NamingConventions.ValidVariableName -- S3's element name.
				$keys[] = (string) $item->Key; // phpcs:ignore WordPress.NamingConventions.ValidVariableName
			}
			$token = 'true' === (string) $xml->IsTruncated ? (string) $xml->NextContinuationToken : ''; // phpcs:ignore WordPress.NamingConventions.ValidVariableName
			if ( '' === $token ) {
				break;
			}
		}
		return $keys;
	}

	private static function parse_xml( $body ) {
		if ( ! function_exists( 'simplexml_load_string' ) ) {
			return null;
		}
		$previous = libxml_use_internal_errors( true );
		$xml      = simplexml_load_string( (string) $body, 'SimpleXMLElement', LIBXML_NONET );
		libxml_clear_errors();
		libxml_use_internal_errors( $previous );
		return false === $xml ? null : $xml;
	}

	private function request( $path, array $query ) {
		$host    = $this->host();
		$headers = $this->sign( 'GET', $host, $path, $query, array(), gmdate( 'Ymd\THis\Z' ) );
		$url     = 'https://' . $host . self::encode_path( $path );
		if ( $query ) {
			$url .= '?' . self::canonical_query( $query );
		}
		unset( $headers['host'] );
		$response = wp_remote_get(
			$url,
			array(
				'timeout'             => self::TIMEOUT,
				'redirection'         => 0,
				'headers'             => $headers,
				'limit_response_size' => self::MAX_BYTES,
			)
		);
		if ( is_wp_error( $response ) ) {
			return $response;
		}
		return array(
			'status' => (int) wp_remote_retrieve_response_code( $response ),
			'body'   => (string) wp_remote_retrieve_body( $response ),
		);
	}

	/**
	 * Signature Version 4 for a request with an empty body. Returns the headers
	 * to send, lower-case names, Authorization included. $extra holds any other
	 * headers to sign (lower-case name => value). Public so the signature can be
	 * checked against AWS's published examples.
	 */
	public function sign( $method, $host, $path, array $query, array $extra, $amz_date ) {
		$date    = substr( $amz_date, 0, 8 );
		$headers = array_merge(
			array_change_key_case( $extra, CASE_LOWER ),
			array(
				'host'                 => $host,
				'x-amz-content-sha256' => self::EMPTY_HASH,
				'x-amz-date'           => $amz_date,
			)
		);
		ksort( $headers );
		$canonical_headers = '';
		foreach ( $headers as $name => $value ) {
			$canonical_headers .= $name . ':' . trim( preg_replace( '/\s+/', ' ', (string) $value ) ) . "\n";
		}
		$signed_headers = implode( ';', array_keys( $headers ) );
		$canonical      = implode(
			"\n",
			array(
				$method,
				self::encode_path( $path ),
				self::canonical_query( $query ),
				$canonical_headers,
				$signed_headers,
				self::EMPTY_HASH,
			)
		);
		$scope   = $date . '/' . $this->region . '/' . self::SERVICE . '/aws4_request';
		$to_sign = implode( "\n", array( self::ALGORITHM, $amz_date, $scope, hash( 'sha256', $canonical ) ) );
		$key     = hash_hmac( 'sha256', $date, 'AWS4' . $this->secret, true );
		$key     = hash_hmac( 'sha256', $this->region, $key, true );
		$key     = hash_hmac( 'sha256', self::SERVICE, $key, true );
		$key     = hash_hmac( 'sha256', 'aws4_request', $key, true );

		$headers['authorization'] = sprintf(
			'%s Credential=%s/%s, SignedHeaders=%s, Signature=%s',
			self::ALGORITHM,
			$this->key_id,
			$scope,
			$signed_headers,
			hash_hmac( 'sha256', $to_sign, $key )
		);
		return $headers;
	}

	/** Each path segment URI-encoded once; the slashes stay. */
	private static function encode_path( $path ) {
		return implode( '/', array_map( 'rawurlencode', explode( '/', (string) $path ) ) );
	}

	private static function canonical_query( array $query ) {
		$pairs = array();
		foreach ( $query as $name => $value ) {
			$pairs[ rawurlencode( (string) $name ) ] = rawurlencode( (string) $value );
		}
		ksort( $pairs, SORT_STRING );
		$parts = array();
		foreach ( $pairs as $name => $value ) {
			$parts[] = $name . '=' . $value;
		}
		return implode( '&', $parts );
	}
}
