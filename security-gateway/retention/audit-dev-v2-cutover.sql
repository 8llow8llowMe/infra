-- Development cutover inventory. All output is aggregated and the transaction is read-only.
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '8s';

WITH inventory AS (
    SELECT
        count(*) FILTER (WHERE NOT versioned_source_required) AS legacy_sessions,
        count(*) FILTER (WHERE versioned_source_required) AS versioned_sessions,
        count(*) FILTER (
            WHERE status IN ('CREATING', 'UPLOADING', 'COMPLETING', 'CANCELING')
        ) AS open_sessions,
        count(*) FILTER (WHERE lease_until > current_timestamp) AS active_leases,
        count(*) FILTER (
            WHERE status = 'UPLOADED' AND scan_status IS NULL
              AND (scan_request_event_id IS NOT NULL OR scan_result_fingerprint IS NOT NULL)
        ) AS unfinished_tracked_scans,
        count(*) FILTER (
            WHERE NOT versioned_source_required AND status = 'UPLOADED' AND scan_status IS NULL
              AND scan_request_event_id IS NULL AND scan_result_fingerprint IS NULL
        ) AS legacy_untracked_scans,
        count(*) FILTER (
            WHERE NOT versioned_source_required AND status = 'UPLOADED' AND scan_status = 'READY'
        ) AS legacy_ready_sessions,
        coalesce(sum(content_length) FILTER (
            WHERE status NOT IN ('CANCELED', 'EXPIRED')
              AND (quarantine_released_at IS NULL OR scan_status = 'READY')
        ), 0) AS environment_reserved_bytes
    FROM product.multipart_upload_session
), owner_usage AS (
    SELECT owner_id, sum(content_length) AS reserved_bytes
    FROM product.multipart_upload_session
    WHERE status NOT IN ('CANCELED', 'EXPIRED') AND quarantine_released_at IS NULL
    GROUP BY owner_id
), pending_events AS (
    SELECT count(*) AS unpublished_scan_requests
    FROM product.outbox
    WHERE event_type = 'multipart-upload-scan-requested' AND published_at IS NULL
)
SELECT jsonb_build_object(
    'legacy_sessions', inventory.legacy_sessions,
    'versioned_sessions', inventory.versioned_sessions,
    'open_sessions', inventory.open_sessions,
    'active_leases', inventory.active_leases,
    'unfinished_tracked_scans', inventory.unfinished_tracked_scans,
    'legacy_untracked_scans', inventory.legacy_untracked_scans,
    'legacy_ready_sessions', inventory.legacy_ready_sessions,
    'unpublished_scan_requests', pending_events.unpublished_scan_requests,
    'environment_reserved_bytes', inventory.environment_reserved_bytes,
    'max_owner_reserved_bytes', coalesce((SELECT max(reserved_bytes) FROM owner_usage), 0),
    'database_has_pending_work',
        inventory.open_sessions > 0 OR inventory.active_leases > 0
        OR inventory.unfinished_tracked_scans > 0 OR pending_events.unpublished_scan_requests > 0
) AS dev_v2_cutover_inventory
FROM inventory CROSS JOIN pending_events;

ROLLBACK;
