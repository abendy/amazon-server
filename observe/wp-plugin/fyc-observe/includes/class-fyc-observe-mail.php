<?php
/**
 * The weekly "what moved" email. bin/send-weekly.php runs it from a system
 * cron on production; nothing else sends it.
 *
 * Once per week: the site records the last week it finished in the
 * fyc_observe_last_sent option, and each subscriber the week they got, so a
 * rerun after a partial failure mails only the ones who were missed.
 */

defined( 'ABSPATH' ) || exit;

class Fyc_Observe_Mail {

	const META_SUBSCRIBED = 'fyc_observe_weekly';
	const META_SENT_WEEK  = 'fyc_observe_sent_week';
	const OPTION_SENT     = 'fyc_observe_last_sent';

	public static function subscribed( $user_id ) {
		return '1' === get_user_meta( (int) $user_id, self::META_SUBSCRIBED, true );
	}

	public static function set_subscribed( $user_id, $on ) {
		if ( $on ) {
			update_user_meta( (int) $user_id, self::META_SUBSCRIBED, '1' );
		} else {
			delete_user_meta( (int) $user_id, self::META_SUBSCRIBED );
		}
	}

	/** Subscribers who can still manage_options now. */
	public static function recipients() {
		$users = get_users(
			array(
				'meta_key'   => self::META_SUBSCRIBED, // phpcs:ignore WordPress.DB.SlowDBQuery -- once a week.
				'meta_value' => '1', // phpcs:ignore WordPress.DB.SlowDBQuery
				'orderby'    => 'ID',
			)
		);
		$out = array();
		foreach ( $users as $user ) {
			if ( user_can( $user, Fyc_Observe_Admin::CAP ) && is_email( $user->user_email ) ) {
				$out[] = $user;
			}
		}
		return $out;
	}

	public static function subject( array $report ) {
		return sprintf( '[%s] FYC traffic: %s', wp_specialchars_decode( get_bloginfo( 'name' ), ENT_QUOTES ), $report['title'] );
	}

	/** Plain text: the moved list, the overflow line, the note and the link. */
	public static function body( array $report ) {
		$lines = array( 'What moved, ' . $report['title'], '' );
		if ( $report['moved'] ) {
			foreach ( $report['moved'] as $item ) {
				$lines[] = '- ' . Fyc_Observe_Reports::kind_label( $item['kind'] ) . ': ' . $item['text'];
			}
		} else {
			$lines[] = 'Nothing moved past its threshold this week.';
		}
		if ( $report['more'] > 0 ) {
			$lines[] = sprintf( 'and %d more in the full report.', $report['more'] );
		}
		if ( '' !== $report['note'] ) {
			$lines[] = '';
			$lines[] = 'Note: ' . $report['note'];
		}
		$lines[] = '';
		$lines[] = 'The full report (site admins only):';
		$lines[] = Fyc_Observe_Admin::url( array( 'week' => $report['week'] ) );
		$lines[] = '';
		$lines[] = 'The report covers both FYC sites. You get this because you subscribed on the report screen; turn it off there.';
		return implode( "\n", $lines ) . "\n";
	}

	/**
	 * One run. $env is WP_ENV. Returns array( exit code, output lines ). The
	 * lines name counts and user IDs, never addresses.
	 */
	public static function run( $env ) {
		if ( 'production' !== $env ) {
			return array( 0, array( sprintf( 'not sending: WP_ENV is %s, not production', '' === (string) $env ? 'unset' : $env ) ) );
		}
		if ( ! Fyc_Observe_Reports::configured() ) {
			return array( 0, array( 'not sending: the reports are not set up on this site (FYC_OBSERVE_* in .env)' ) );
		}
		$latest = Fyc_Observe_Reports::latest( true );
		if ( 'ok' !== $latest['state'] ) {
			$why = 'missing' === $latest['state'] ? 'latest.json is not in the bucket' : $latest['error'];
			return array( 1, array( 'failed: ' . $why ) );
		}
		$report = $latest['report'];
		if ( ! $report ) {
			return array( 0, array( 'not sending: latest.json holds no weekly report yet' ) );
		}
		$week = $report['week'];
		// ISO weeks sort as text (2026-W53 < 2027-W01). A week at or before the last one sent
		// never goes out, so rebuilding an older report can't mail it again.
		$last_sent = (string) get_option( self::OPTION_SENT, '' );
		if ( '' !== $last_sent && strcmp( $week, $last_sent ) <= 0 ) {
			return array( 0, array( sprintf( 'not sending: %s is not after %s, the last week sent', $week, $last_sent ) ) );
		}

		$subject = self::subject( $report );
		$body    = self::body( $report );
		$sent    = 0;
		$skipped = 0;
		$failed  = array();
		$users   = self::recipients();
		foreach ( $users as $user ) {
			$user_sent = (string) get_user_meta( $user->ID, self::META_SENT_WEEK, true );
			if ( '' !== $user_sent && strcmp( $week, $user_sent ) <= 0 ) {
				++$skipped;
				continue;
			}
			if ( wp_mail( $user->user_email, $subject, $body, array( 'Content-Type: text/plain; charset=UTF-8' ) ) ) {
				update_user_meta( $user->ID, self::META_SENT_WEEK, $week );
				++$sent;
			} else {
				$failed[] = (int) $user->ID;
			}
		}

		$summary = sprintf( '%s: %d sent, %d already had it, %d failed, of %d subscriber(s)', $week, $sent, $skipped, count( $failed ), count( $users ) );
		if ( $failed ) {
			return array( 1, array( $summary, 'failed for user ID(s) ' . implode( ', ', $failed ) . '; rerun to retry them' ) );
		}
		update_option( self::OPTION_SENT, $week, false );
		return array( 0, array( $summary ) );
	}
}
