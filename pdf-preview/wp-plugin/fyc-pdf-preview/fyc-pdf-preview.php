<?php
/**
 * Plugin Name: FYC PDF previews
 * Description: Draws page 1 of each uploaded PDF as an image in the background, after the upload finishes, so a theme can show the page without loading the PDF. Installed by amazon-server-converge.
 * Version: 1.0.0
 * Author: Amazon FYC platform
 *
 * The plugin lives in the _server repository (pdf-preview/wp-plugin/) and is
 * copied into each site's web/app/mu-plugins/fyc-pdf-preview/ on staging and
 * production.
 *
 * WordPress core draws a PDF's preview images (the "-pdf.jpg" sizes in the
 * attachment's metadata) inside the upload request when Imagick can read
 * PDFs. This plugin moves that step to a one-off WP-Cron job, so the upload
 * returns at once, and retries a draw that fails. Themes read the images
 * through the standard API (image_get_intermediate_size). bin/backfill.php
 * draws them for PDFs uploaded before the plugin.
 */

defined( 'ABSPATH' ) || exit;

final class Fyc_Pdf_Preview {

	/** The one-off WP-Cron job; its one argument is the attachment ID. */
	const HOOK = 'fyc_pdf_preview_draw';

	/** Failed draws so far, on the attachment. Removed once a draw works. */
	const ATTEMPTS_META = '_fyc_pdf_preview_attempts';

	const MAX_ATTEMPTS = 3;

	const RETRY_SECONDS = 600;

	/**
	 * Core's PDF sizes plus medium_large (768 px wide), which theme tiles
	 * use: three times a 251 px tile.
	 */
	const SIZES = array( 'thumbnail', 'medium', 'medium_large', 'large' );

	/** True only while draw() runs core's metadata step. */
	private static $drawing = false;

	public static function boot() {
		add_filter( 'fallback_intermediate_image_sizes', array( __CLASS__, 'sizes' ), 10, 1 );
		add_filter( 'wp_generate_attachment_metadata', array( __CLASS__, 'queue' ), 10, 2 );
		add_action( self::HOOK, array( __CLASS__, 'draw' ) );
	}

	/**
	 * Outside a draw core gets no sizes, so an upload never waits on
	 * Ghostscript.
	 *
	 * @param string[] $sizes Core's fallback sizes.
	 * @return string[]
	 */
	public static function sizes( $sizes ) {
		return self::$drawing ? self::SIZES : array();
	}

	/**
	 * After an upload or a replaced file, queues the draw for a PDF that has
	 * no preview yet.
	 *
	 * @param array $metadata      The attachment's new metadata.
	 * @param int   $attachment_id The attachment.
	 * @return array The metadata, unchanged.
	 */
	public static function queue( $metadata, $attachment_id ) {
		if ( self::$drawing || ! self::is_pdf( $attachment_id ) || ! empty( $metadata['sizes'] ) ) {
			return $metadata;
		}
		delete_post_meta( $attachment_id, self::ATTEMPTS_META );
		self::schedule( $attachment_id, 0 );
		return $metadata;
	}

	/**
	 * Draws page 1 of one PDF into its preview sizes.
	 *
	 * @param int $attachment_id The attachment.
	 * @return string drawn, present (already had a preview), failed (gave
	 *                up), retry (queued again), missing (no file) or skipped
	 *                (not a PDF).
	 */
	public static function draw( $attachment_id ) {
		$attachment_id = (int) $attachment_id;
		if ( ! self::is_pdf( $attachment_id ) ) {
			return 'skipped';
		}
		$metadata = wp_get_attachment_metadata( $attachment_id );
		if ( ! empty( $metadata['sizes'] ) ) {
			delete_post_meta( $attachment_id, self::ATTEMPTS_META );
			return 'present';
		}
		$file = get_attached_file( $attachment_id );
		if ( ! $file || ! is_readable( $file ) ) {
			error_log( sprintf( 'fyc-pdf-preview: attachment %d has no readable file', $attachment_id ) );
			return 'missing';
		}

		require_once ABSPATH . 'wp-admin/includes/image.php';
		self::$drawing = true;
		try {
			$metadata = wp_generate_attachment_metadata( $attachment_id, $file );
		} finally {
			self::$drawing = false;
		}
		wp_update_attachment_metadata( $attachment_id, $metadata );

		if ( ! empty( $metadata['sizes'] ) ) {
			delete_post_meta( $attachment_id, self::ATTEMPTS_META );
			return 'drawn';
		}
		return self::retry( $attachment_id );
	}

	/**
	 * Counts a failed draw and queues another, up to MAX_ATTEMPTS.
	 *
	 * @param int $attachment_id The attachment.
	 * @return string failed or retry.
	 */
	private static function retry( $attachment_id ) {
		$attempts = (int) get_post_meta( $attachment_id, self::ATTEMPTS_META, true ) + 1;
		update_post_meta( $attachment_id, self::ATTEMPTS_META, $attempts );
		if ( $attempts >= self::MAX_ATTEMPTS ) {
			error_log( sprintf( 'fyc-pdf-preview: gave up on attachment %d after %d attempts', $attachment_id, $attempts ) );
			return 'failed';
		}
		self::schedule( $attachment_id, self::RETRY_SECONDS );
		return 'retry';
	}

	private static function schedule( $attachment_id, $delay ) {
		$args = array( (int) $attachment_id );
		if ( ! wp_next_scheduled( self::HOOK, $args ) ) {
			wp_schedule_single_event( time() + $delay, self::HOOK, $args );
		}
	}

	private static function is_pdf( $attachment_id ) {
		return 'application/pdf' === get_post_mime_type( $attachment_id );
	}
}

Fyc_Pdf_Preview::boot();
