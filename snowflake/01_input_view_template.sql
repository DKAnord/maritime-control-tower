-- =============================================================================
-- 01_input_view_template.sql
-- Clean-room Snowflake input view contract for Container Control Tower.
-- Grain: (shipment_ref, container_id) -- container_id may be NULL for
-- vessel-only / pre-containerized booking rows (VESSEL_PROXY fidelity).
--
-- Replace the placeholder CTEs (`src_shipments`, `src_containers`) with your
-- warehouse ERP / TMS tables. No proprietary schema or company names included.
-- =============================================================================

CREATE OR REPLACE VIEW ANALYTICS.SUPPLY_CHAIN.V_CONTAINER_TRACKING_INPUT AS
WITH src_shipments AS (
    -- Map your ERP / TMS ocean shipment header table here
    SELECT
        CAST(NULL AS VARCHAR(64))        AS shipment_ref,
        CAST(NULL AS VARCHAR(10))        AS carrier_scac,
        CAST(NULL AS VARCHAR(16))        AS vessel_imo,
        CAST(NULL AS VARCHAR(120))       AS vessel_name,
        CAST(NULL AS VARCHAR(32))        AS voyage_number,
        CAST(NULL AS VARCHAR(10))        AS pol_locode,
        CAST(NULL AS VARCHAR(10))        AS pod_locode,
        CAST(NULL AS VARCHAR(120))       AS transshipment_ports,  -- comma-separated UN/LOCODEs
        CAST(NULL AS VARCHAR(32))        AS final_dc_code,
        CAST(NULL AS VARCHAR(16))        AS route_regime,         -- SUEZ | CAPE | PANAMA | DIRECT
        CAST(NULL AS VARCHAR(24))        AS stage,                -- S0_BOOKED .. S8_DELIVERED
        CAST(NULL AS TIMESTAMP_TZ)       AS po_ship_date_utc,
        CAST(NULL AS TIMESTAMP_TZ)       AS atd_utc,
        CAST(NULL AS TIMESTAMP_TZ)       AS etd_utc,
        CAST(NULL AS TIMESTAMP_TZ)       AS system_eta_utc,
        CAST(NULL AS VARCHAR(32))        AS system_eta_milestone, -- VESSEL_POD_BERTH | DC_DELIVERY
        CAST(NULL AS TIMESTAMP_TZ)       AS carrier_eta_utc,
        CAST(NULL AS VARCHAR(64))        AS pod_timezone,         -- IANA TZ, e.g. Europe/Copenhagen
        CAST(NULL AS VARCHAR(16))        AS criticality_tier,     -- CRITICAL | HIGH | STANDARD | LOW
        CAST(NULL AS NUMBER(14, 2))      AS cargo_value_usd,
        CAST(NULL AS DATE)               AS stockout_date,
        CAST(NULL AS NUMBER(5, 0))       AS free_days_demurrage,
        CAST(NULL AS NUMBER(5, 0))       AS free_days_detention,
        CAST(NULL AS VARCHAR(16))        AS free_day_calendar,    -- CALENDAR | WORKING
        CAST(NULL AS BOOLEAN)            AS combined_dnd,
        CAST(NULL AS NUMBER(6, 2))       AS inland_dray_days
    WHERE 1 = 0
),
src_containers AS (
    -- Map your container-level equipment table here (LEFT JOIN allows vessel-only rows)
    SELECT
        CAST(NULL AS VARCHAR(64))        AS shipment_ref,
        CAST(NULL AS VARCHAR(20))        AS container_id,         -- ISO 6346 (nullable)
        CAST(NULL AS VARCHAR(16))        AS equipment_type,       -- 20FT | 40FT | 40HC | 40RF
        CAST(NULL AS TIMESTAMP_TZ)       AS gate_in_utc,
        CAST(NULL AS TIMESTAMP_TZ)       AS pod_arrival_actual_utc,
        CAST(NULL AS TIMESTAMP_TZ)       AS pod_discharge_actual_utc
    WHERE 1 = 0
)
SELECT
    s.shipment_ref,
    NULLIF(REGEXP_REPLACE(UPPER(TRIM(COALESCE(c.container_id, ''))), '[^A-Z0-9]', ''), '')
                                                                  AS container_id,
    UPPER(TRIM(s.carrier_scac))                                   AS carrier_scac,
    REGEXP_REPLACE(COALESCE(s.vessel_imo, ''), '[^0-9]', '')      AS vessel_imo,
    s.vessel_name,
    s.voyage_number,
    UPPER(TRIM(s.pol_locode))                                     AS pol_locode,
    UPPER(TRIM(s.pod_locode))                                     AS pod_locode,
    s.transshipment_ports,
    s.final_dc_code,
    COALESCE(UPPER(TRIM(s.route_regime)), 'DIRECT')               AS route_regime,
    COALESCE(UPPER(TRIM(s.stage)), 'S3_IN_TRANSIT')               AS stage,
    CONVERT_TIMEZONE('UTC', TRY_TO_TIMESTAMP_TZ(TO_VARCHAR(s.po_ship_date_utc)))
                                                                  AS po_ship_date_utc,
    CONVERT_TIMEZONE('UTC', TRY_TO_TIMESTAMP_TZ(TO_VARCHAR(c.gate_in_utc)))
                                                                  AS gate_in_utc,
    CONVERT_TIMEZONE('UTC', TRY_TO_TIMESTAMP_TZ(TO_VARCHAR(s.atd_utc)))
                                                                  AS atd_utc,
    CONVERT_TIMEZONE('UTC', TRY_TO_TIMESTAMP_TZ(TO_VARCHAR(s.etd_utc)))
                                                                  AS etd_utc,
    CONVERT_TIMEZONE('UTC', TRY_TO_TIMESTAMP_TZ(TO_VARCHAR(s.system_eta_utc)))
                                                                  AS system_eta_utc,
    COALESCE(UPPER(TRIM(s.system_eta_milestone)), 'VESSEL_POD_BERTH')
                                                                  AS system_eta_milestone,
    CONVERT_TIMEZONE('UTC', TRY_TO_TIMESTAMP_TZ(TO_VARCHAR(s.carrier_eta_utc)))
                                                                  AS carrier_eta_utc,
    COALESCE(s.pod_timezone, 'UTC')                               AS pod_timezone,
    COALESCE(UPPER(TRIM(c.equipment_type)), '40HC')               AS equipment_type,
    COALESCE(UPPER(TRIM(s.criticality_tier)), 'STANDARD')         AS criticality_tier,
    GREATEST(0.00, COALESCE(s.cargo_value_usd, 85000.00))         AS cargo_value_usd,
    s.stockout_date,
    GREATEST(0, COALESCE(s.free_days_demurrage, 5))               AS free_days_demurrage,
    GREATEST(0, COALESCE(s.free_days_detention, 7))               AS free_days_detention,
    COALESCE(UPPER(TRIM(s.free_day_calendar)), 'CALENDAR')        AS free_day_calendar,
    COALESCE(s.combined_dnd, FALSE)                               AS combined_dnd,
    GREATEST(0.0, COALESCE(s.inland_dray_days, 3.0))              AS inland_dray_days,
    CONVERT_TIMEZONE('UTC', TRY_TO_TIMESTAMP_TZ(TO_VARCHAR(c.pod_arrival_actual_utc)))
                                                                  AS pod_arrival_actual_utc,
    CONVERT_TIMEZONE('UTC', TRY_TO_TIMESTAMP_TZ(TO_VARCHAR(c.pod_discharge_actual_utc)))
                                                                  AS pod_discharge_actual_utc
FROM src_shipments AS s
LEFT JOIN src_containers AS c
    ON s.shipment_ref = c.shipment_ref;
