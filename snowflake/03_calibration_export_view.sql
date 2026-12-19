-- =============================================================================
-- 03_calibration_export_view.sql
-- Regime-stratified ERP Standard Lead-Time Calibration review view.
-- Enforces n >= 5 sample guard and separates SUEZ vs. CAPE transit regimes
-- so ERP planners never average across structural routing shifts.
-- =============================================================================

CREATE OR REPLACE VIEW ANALYTICS.SUPPLY_CHAIN.V_STD_LT_CALIBRATION_REVIEW AS
WITH completed_shipments AS (
    SELECT
        pol_locode,
        pod_locode,
        carrier_scac,
        route_regime,
        DATEDIFF('hour', atd_utc, pod_arrival_actual_utc) / 24.0 AS actual_transit_days
    FROM ANALYTICS.SUPPLY_CHAIN.V_CONTAINER_TRACKING_INPUT
    WHERE atd_utc IS NOT NULL
      AND pod_arrival_actual_utc IS NOT NULL
      AND pod_arrival_actual_utc > atd_utc
),
latest_std_lt AS (
    SELECT
        pol_locode,
        pod_locode,
        COALESCE(carrier_scac, '*')                                 AS carrier_scac,
        route_regime,
        std_lt_op_days,
        std_lt_buf_days
    FROM ANALYTICS.SUPPLY_CHAIN.T_LANE_STD_LEAD_TIMES
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY pol_locode, pod_locode, COALESCE(carrier_scac, '*'), route_regime
        ORDER BY effective_from DESC
    ) = 1
),
lane_stats AS (
    SELECT
        cs.pol_locode,
        cs.pod_locode,
        cs.carrier_scac,
        cs.route_regime,
        COUNT(*)                                                    AS sample_size,
        PERCENTILE_CONT(0.10) WITHIN GROUP (ORDER BY cs.actual_transit_days) AS p10_days,
        PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY cs.actual_transit_days) AS p50_days,
        PERCENTILE_CONT(0.80) WITHIN GROUP (ORDER BY cs.actual_transit_days) AS p80_days,
        PERCENTILE_CONT(0.90) WITHIN GROUP (ORDER BY cs.actual_transit_days) AS p90_days,
        ROUND(
            100.0 * AVG(
                CASE WHEN st.std_lt_op_days IS NOT NULL AND cs.actual_transit_days > st.std_lt_op_days
                     THEN 1.0 ELSE 0.0 END
            ),
            1
        )                                                           AS late_share_pct,
        MAX(st.std_lt_op_days)                                      AS std_lt_op_days,
        MAX(st.std_lt_buf_days)                                     AS std_lt_buf_days
    FROM completed_shipments AS cs
    LEFT JOIN latest_std_lt AS st
        ON cs.pol_locode = st.pol_locode
       AND cs.pod_locode = st.pod_locode
       AND cs.carrier_scac = st.carrier_scac
       AND cs.route_regime = st.route_regime
    GROUP BY 1, 2, 3, 4
),
scored AS (
    SELECT
        pol_locode,
        pod_locode,
        carrier_scac,
        route_regime,
        sample_size,
        ROUND(p10_days, 1)                                          AS observed_p10_days,
        ROUND(p50_days, 1)                                          AS observed_p50_days,
        ROUND(p80_days, 1)                                          AS observed_p80_days,
        ROUND(p90_days, 1)                                          AS observed_p90_days,
        late_share_pct,
        std_lt_op_days                                              AS current_op_days,
        std_lt_buf_days                                             AS current_buf_days,
        ROUND(p50_days - std_lt_op_days, 2)                         AS std_lt_bias_days,
        CASE
            WHEN sample_size < 5 THEN NULL
            ELSE CAST(CEIL(p50_days) AS FLOAT)
        END                                                         AS recommended_op_days,
        CASE
            WHEN sample_size < 5 THEN NULL
            ELSE GREATEST(2.0, CAST(CEIL(GREATEST(0.0, p80_days - p50_days)) AS FLOAT))
        END                                                         AS recommended_buf_days,
        CASE
            WHEN sample_size < 5 THEN 'INSUFFICIENT_DATA'
            WHEN std_lt_op_days IS NULL THEN 'NO_STD_LT'
            WHEN (p50_days - std_lt_op_days) > 2.0 AND late_share_pct >= 65.0 THEN 'INCREASE_STD_LT'
            WHEN (p50_days - std_lt_op_days) < -3.0
             AND (p80_days - (std_lt_op_days + COALESCE(std_lt_buf_days, 4.0))) < -2.0 THEN 'DECREASE_STD_LT'
            WHEN (p90_days - p50_days) > 7.0
              OR (p80_days - (std_lt_op_days + COALESCE(std_lt_buf_days, 4.0))) > 2.0 THEN 'WIDEN_BUFFER'
            ELSE 'CALIBRATED'
        END                                                         AS status
    FROM lane_stats
)
SELECT
    pol_locode,
    pod_locode,
    carrier_scac,
    route_regime,
    sample_size,
    current_op_days,
    current_buf_days,
    observed_p10_days,
    observed_p50_days,
    observed_p80_days,
    observed_p90_days,
    late_share_pct,
    std_lt_bias_days,
    recommended_op_days,
    recommended_buf_days,
    CASE
        WHEN recommended_op_days IS NULL OR current_op_days IS NULL THEN 0.0
        ELSE ROUND(recommended_op_days - current_op_days, 1)
    END                                                             AS delta_op_days,
    CASE
        WHEN recommended_buf_days IS NULL OR current_buf_days IS NULL THEN 0.0
        ELSE ROUND(recommended_buf_days - current_buf_days, 1)
    END                                                             AS delta_buf_days,
    status
FROM scored;
