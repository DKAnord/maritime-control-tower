-- =============================================================================
-- 02_std_lt_and_snapshots.sql
-- ERP Standard Lead-Time table stratified by (POL, POD, Carrier, Route Regime)
-- plus optional daily ETA snapshot history table for slip-curve analytics.
-- =============================================================================

CREATE TABLE IF NOT EXISTS ANALYTICS.SUPPLY_CHAIN.T_LANE_STD_LEAD_TIMES (
    pol_locode          VARCHAR(10)    NOT NULL,
    pod_locode          VARCHAR(10)    NOT NULL,
    carrier_scac        VARCHAR(10)    NOT NULL,
    route_regime        VARCHAR(16)    NOT NULL DEFAULT 'DIRECT', -- SUEZ | CAPE | PANAMA | DIRECT
    std_lt_op_days      NUMBER(6, 2)   NOT NULL,
    std_lt_buf_days     NUMBER(6, 2)   NOT NULL DEFAULT 4.00,
    pod_dwell_days      NUMBER(6, 2)   NOT NULL DEFAULT 3.50,
    inland_dray_days    NUMBER(6, 2)   NOT NULL DEFAULT 3.00,
    effective_from      DATE           NOT NULL DEFAULT CURRENT_DATE(),
    notes               VARCHAR(255),
    updated_at_utc      TIMESTAMP_TZ   NOT NULL DEFAULT CURRENT_TIMESTAMP(),
    CONSTRAINT pk_lane_std_lt PRIMARY KEY (
        pol_locode, pod_locode, carrier_scac, route_regime, effective_from
    )
);

-- Optional append-only daily snapshot table for 14-day ETA slip tracking
CREATE TABLE IF NOT EXISTS ANALYTICS.SUPPLY_CHAIN.T_CONTAINER_ETA_SNAPSHOTS (
    snapshot_date_utc   DATE           NOT NULL,
    captured_at_utc     TIMESTAMP_TZ   NOT NULL DEFAULT CURRENT_TIMESTAMP(),
    shipment_ref        VARCHAR(64)    NOT NULL,
    container_id        VARCHAR(20),
    pol_locode          VARCHAR(10)    NOT NULL,
    pod_locode          VARCHAR(10)    NOT NULL,
    carrier_scac        VARCHAR(10)    NOT NULL,
    route_regime        VARCHAR(16)    NOT NULL,
    system_eta_utc      TIMESTAMP_TZ   NOT NULL,
    carrier_eta_utc     TIMESTAMP_TZ,
    ais_eta_utc         TIMESTAMP_TZ,
    expected_p50_utc    TIMESTAMP_TZ   NOT NULL,
    expected_p80_utc    TIMESTAMP_TZ,
    diff_exp_vs_sys_d   NUMBER(6, 2),
    pace_status         VARCHAR(20),
    silent_slip         BOOLEAN        DEFAULT FALSE,
    risk_score          NUMBER(5, 2),
    dnd_exposure_usd    NUMBER(12, 2)
);
