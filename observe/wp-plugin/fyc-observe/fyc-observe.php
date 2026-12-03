<?php
/**
 * Plugin Name: FYC traffic reports
 * Description: Dashboard → FYC traffic. Shows the traffic dashboard and the weekly reports from their private bucket to site administrators, adds the "FYC traffic: what moved" dashboard widget, and the weekly email switch. Installed by amazon-server-converge.
 * Version: 1.0.0
 * Author: Amazon FYC platform
 *
 * The plugin lives in the _server repository (observe/wp-plugin/) and is
 * copied into each site's web/app/mu-plugins/fyc-observe/ on staging and
 * production. The reports come from observe/ on the devbox, through S3.
 * Settings come from the site's .env (FYC_OBSERVE_*); without them every
 * screen says the reports aren't set up.
 */

defined( 'ABSPATH' ) || exit;

define( 'FYC_OBSERVE_DIR', __DIR__ );
define( 'FYC_OBSERVE_VERSION', '1.0.0' );

require_once __DIR__ . '/includes/class-fyc-observe-s3.php';
require_once __DIR__ . '/includes/class-fyc-observe-reports.php';
require_once __DIR__ . '/includes/class-fyc-observe-admin.php';
require_once __DIR__ . '/includes/class-fyc-observe-mail.php';

// Admin screens only; the front end gets nothing from this plugin.
if ( is_admin() ) {
	add_action( 'plugins_loaded', array( 'Fyc_Observe_Admin', 'boot' ) );
}
