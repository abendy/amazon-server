<?php
/**
 * Dashboard → FYC traffic, the "FYC traffic: what moved" dashboard widget, and
 * the weekly email switch. Everything checks manage_options; the switch also
 * checks a nonce. Report content only ever reaches these admin screens: there
 * is no front-end, REST or admin-ajax route.
 */

defined( 'ABSPATH' ) || exit;

class Fyc_Observe_Admin {

	const PAGE   = 'fyc-observe';
	const CAP    = 'manage_options';
	const HOOK   = 'dashboard_page_fyc-observe';
	const WIDGET = 'fyc_observe_moved';

	public static function boot() {
		add_action( 'admin_menu', array( __CLASS__, 'menu' ) );
		add_action( 'admin_enqueue_scripts', array( __CLASS__, 'assets' ) );
		add_action( 'wp_dashboard_setup', array( __CLASS__, 'widget' ) );
		add_action( 'admin_post_fyc_observe_subscribe', array( __CLASS__, 'handle_subscribe' ) );
	}

	public static function url( array $args = array() ) {
		return add_query_arg( array_merge( array( 'page' => self::PAGE ), $args ), admin_url( 'index.php' ) );
	}

	public static function menu() {
		add_dashboard_page( 'FYC traffic', 'FYC traffic', self::CAP, self::PAGE, array( __CLASS__, 'render' ) );
	}

	public static function assets( $hook ) {
		if ( self::HOOK !== $hook && 'index.php' !== $hook ) {
			return;
		}
		wp_enqueue_style( 'fyc-observe', plugins_url( 'assets/observe.css', FYC_OBSERVE_DIR . '/fyc-observe.php' ), array(), FYC_OBSERVE_VERSION );
	}

	// ---- the weekly email switch ---------------------------------------------

	public static function handle_subscribe() {
		if ( ! current_user_can( self::CAP ) ) {
			wp_die( 'You are not allowed to change the traffic report email.', 403 );
		}
		check_admin_referer( 'fyc_observe_subscribe' );
		$on = ! empty( $_POST['fyc_observe_weekly'] );
		Fyc_Observe_Mail::set_subscribed( get_current_user_id(), $on );
		wp_safe_redirect( self::url( array( 'fyc_observe_saved' => $on ? 'on' : 'off' ) ) );
		exit;
	}

	private static function render_subscribe() {
		$on = Fyc_Observe_Mail::subscribed( get_current_user_id() );
		echo '<form class="fyc-observe-subscribe" method="post" action="' . esc_url( admin_url( 'admin-post.php' ) ) . '">';
		echo '<input type="hidden" name="action" value="fyc_observe_subscribe">';
		wp_nonce_field( 'fyc_observe_subscribe' );
		echo '<label><input type="checkbox" name="fyc_observe_weekly" value="1"' . checked( $on, true, false ) . '> Email me the weekly "what moved" summary on Mondays</label> ';
		submit_button( 'Save', 'secondary', 'submit', false );
		echo '<p class="description">The report covers both FYC sites, so one subscription, on either site, is enough. The email lists what moved and links here; it never carries the full report.</p>';
		echo '</form>';
	}

	// ---- the screen -----------------------------------------------------------

	public static function render() {
		if ( ! current_user_can( self::CAP ) ) {
			wp_die( 'You are not allowed to see the traffic reports.', 403 );
		}
		// phpcs:disable WordPress.Security.NonceVerification -- read-only views.
		$week  = sanitize_text_field( wp_unslash( $_GET['week'] ?? '' ) );
		$saved = sanitize_key( $_GET['fyc_observe_saved'] ?? '' );
		// phpcs:enable
		if ( ! Fyc_Observe_Reports::valid_week( $week ) ) {
			$week = '';
		}

		echo '<div class="wrap fyc-observe">';
		echo '<h1>FYC traffic</h1>';
		if ( 'on' === $saved ) {
			echo '<div class="notice notice-success is-dismissible"><p>Subscribed. The next summary comes on Monday.</p></div>';
		} elseif ( 'off' === $saved ) {
			echo '<div class="notice notice-success is-dismissible"><p>Unsubscribed. No more weekly emails.</p></div>';
		}
		self::render_subscribe();

		if ( ! Fyc_Observe_Reports::configured() ) {
			echo '<div class="notice notice-info inline"><p>The traffic reports aren\'t set up on this site yet.</p></div>';
			echo '</div>';
			return;
		}

		self::render_picker( $week );
		$read = Fyc_Observe_Reports::fetch( '' === $week ? 'latest.html' : Fyc_Observe_Reports::week_key( $week ) );
		if ( 'ok' === $read['state'] ) {
			// srcdoc needs every & and quote encoded, existing entities included, so
			// the document arrives byte for byte (esc_attr() skips existing entities).
			// The sandbox allows scripts for the charts' hover, without same-origin:
			// the page cannot reach this admin session.
			printf(
				'<iframe class="fyc-observe-frame" title="%s" sandbox="allow-scripts" referrerpolicy="no-referrer" srcdoc="%s"></iframe>',
				esc_attr( '' === $week ? 'Traffic dashboard, today' : 'Traffic report ' . $week ),
				htmlspecialchars( $read['body'], ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8', true )
			);
		} elseif ( 'missing' === $read['state'] ) {
			echo '<div class="notice notice-warning inline"><p>' . esc_html( '' === $week ? 'No dashboard page has been uploaded yet.' : 'There is no report for ' . $week . '.' ) . '</p></div>';
		} else {
			echo '<div class="notice notice-error inline"><p>' . esc_html( 'The report couldn\'t be loaded: ' . $read['error'] . ' Try again in a few minutes.' ) . '</p></div>';
		}
		echo '</div>';
	}

	private static function render_picker( $week ) {
		$weeks  = Fyc_Observe_Reports::weeks();
		$latest = Fyc_Observe_Reports::latest();
		echo '<form class="fyc-observe-picker" method="get" action="' . esc_url( admin_url( 'index.php' ) ) . '">';
		echo '<input type="hidden" name="page" value="' . esc_attr( self::PAGE ) . '">';
		echo '<label for="fyc-observe-week">Show</label> <select id="fyc-observe-week" name="week">';
		echo '<option value=""' . selected( $week, '', false ) . '>Today</option>';
		foreach ( $weeks['weeks'] as $item ) {
			echo '<option value="' . esc_attr( $item ) . '"' . selected( $week, $item, false ) . '>' . esc_html( 'Week report ' . $item ) . '</option>';
		}
		echo '</select> ';
		submit_button( 'Open', 'secondary', '', false );
		if ( '' === $week && ! empty( $latest['page']['built_at'] ) && is_string( $latest['page']['built_at'] ) ) {
			$until = is_string( $latest['page']['observed_until'] ?? null ) ? $latest['page']['observed_until'] : '';
			echo ' <span class="description">' . esc_html( 'Built ' . $latest['page']['built_at'] . ( '' !== $until ? ', data to ' . $until : '' ) ) . '</span>';
		}
		if ( 'error' === $weeks['state'] ) {
			echo '<p class="description">' . esc_html( 'The list of weekly reports couldn\'t be loaded: ' . $weeks['error'] ) . '</p>';
		}
		echo '</form>';
	}

	// ---- the dashboard widget -------------------------------------------------

	public static function widget() {
		if ( ! current_user_can( self::CAP ) ) {
			return;
		}
		wp_add_dashboard_widget( self::WIDGET, 'FYC traffic: what moved', array( __CLASS__, 'render_widget' ) );
	}

	public static function render_widget() {
		if ( ! current_user_can( self::CAP ) ) {
			return;
		}
		echo '<div class="fyc-observe-widget">';
		if ( ! Fyc_Observe_Reports::configured() ) {
			echo '<p>The traffic reports aren\'t set up on this site yet.</p></div>';
			return;
		}
		$latest = Fyc_Observe_Reports::latest();
		$report = $latest['report'];
		if ( 'error' === $latest['state'] ) {
			echo '<p>' . esc_html( 'The latest report couldn\'t be loaded: ' . $latest['error'] ) . '</p>';
		} elseif ( ! $report ) {
			echo '<p>No weekly report yet. Each one comes out on a Monday.</p>';
		} else {
			echo '<p class="fyc-observe-title"><strong>' . esc_html( $report['title'] ) . '</strong></p>';
			if ( $report['moved'] ) {
				echo '<ul class="fyc-observe-moved">';
				foreach ( $report['moved'] as $item ) {
					printf(
						'<li><span class="fyc-observe-kind fyc-observe-kind-%s">%s</span> %s</li>',
						esc_attr( sanitize_html_class( $item['kind'] ) ),
						esc_html( Fyc_Observe_Reports::kind_label( $item['kind'] ) ),
						esc_html( $item['text'] )
					);
				}
				echo '</ul>';
			} else {
				echo '<p>Nothing moved past its threshold this week.</p>';
			}
			if ( $report['more'] > 0 ) {
				echo '<p>' . esc_html( sprintf( 'and %d more in the full report.', $report['more'] ) ) . '</p>';
			}
			if ( '' !== $report['note'] ) {
				echo '<p class="fyc-observe-note">' . esc_html( $report['note'] ) . '</p>';
			}
		}
		$link = $report ? self::url( array( 'week' => $report['week'] ) ) : self::url();
		echo '<p><a href="' . esc_url( $link ) . '">' . esc_html( $report ? 'Open the full report' : 'Open the traffic dashboard' ) . '</a></p>';
		echo '</div>';
	}
}
