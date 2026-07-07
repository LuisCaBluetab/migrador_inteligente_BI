CREATE DATABASE IF NOT EXISTS bbva_poc_migration;

-- ➔ Estructura para la tabla: bbva_poc_migration.cb_pg_engi_alpha_errors_canales_v3_aws
CREATE EXTERNAL TABLE IF NOT EXISTS bbva_poc_migration.cb_pg_engi_alpha_errors_canales_v3_aws (
    `application_unit_id` STRING,
    `object_name` STRING,
    `user_local_id_format_type` STRING,
    `user_status_type` STRING,
    `record_update_type` STRING,
    `count` STRING,
    `estado_usuario` STRING,
    `gf_cutoff_date` STRING
)
ROW FORMAT DELIMITED
FIELDS TERMINATED BY '|' 
STORED AS TEXTFILE
LOCATION 's3://bbva-poc-migration-data/public/cb_pg_engi_alpha_errors_canales_v3_aws/'
TBLPROPERTIES ('skip.header.line.count'='1');

-- ➔ Estructura para la tabla: bbva_poc_migration.cb_pg_engi_alpha_errors_kusu_his_original_aws
CREATE EXTERNAL TABLE IF NOT EXISTS bbva_poc_migration.cb_pg_engi_alpha_errors_kusu_his_original_aws (
    `count` STRING,
    `gf_cutoff_date` STRING,
    `user_local_id_format_type` STRING,
    `user_status_type` STRING
)
ROW FORMAT DELIMITED
FIELDS TERMINATED BY '|' 
STORED AS TEXTFILE
LOCATION 's3://bbva-poc-migration-data/public/cb_pg_engi_alpha_errors_kusu_his_original_aws/'
TBLPROPERTIES ('skip.header.line.count'='1');

-- ➔ Estructura para la tabla: bbva_poc_migration.cb_pg_engi_kpis_ivr_call_original_aws
CREATE EXTERNAL TABLE IF NOT EXISTS bbva_poc_migration.cb_pg_engi_kpis_ivr_call_original_aws (
    `year_id` STRING,
    `month_id` STRING,
    `format_month` STRING,
    `banking_type` STRING,
    `segment_customer_type` STRING,
    `call_line_id` STRING,
    `identified_call_id` STRING,
    `intent_id` STRING,
    `redirected_call` STRING,
    `duration_filter` STRING,
    `cc_redirected_call` STRING,
    `digital_customer_id` STRING,
    `attention_model` STRING,
    `self_service_def` STRING,
    `call_count_number` STRING,
    `duration_call` STRING,
    `selfservice` STRING,
    `continue_flow` STRING,
    `hangup_flow` STRING,
    `hangup_intent` STRING,
    `lock_acc` STRING,
    `deep_link` STRING,
    `call_to_cc` STRING,
    `call_to_gr` STRING,
    `identified_call` STRING,
    `attention_model_met` STRING,
    `attention_gr_cc` STRING,
    `duration_dem_metric` STRING,
    `hangup_total` STRING
)
ROW FORMAT DELIMITED
FIELDS TERMINATED BY '|' 
STORED AS TEXTFILE
LOCATION 's3://bbva-poc-migration-data/public/cb_pg_engi_kpis_ivr_call_original_aws/'
TBLPROPERTIES ('skip.header.line.count'='1');

-- ➔ Estructura para la tabla: bbva_poc_migration.pg_ncib_acquiring360_aws
CREATE EXTERNAL TABLE IF NOT EXISTS bbva_poc_migration.pg_ncib_acquiring360_aws (
    `brand` STRING,
    `medio_de_venta` STRING,
    `avg(fee_per)` STRING,
    `avg(percent)` STRING,
    `clientes` STRING,
    `company_id` STRING,
    `count(commerce_id)` STRING,
    `final_type` STRING,
    `months` STRING,
    `sum(acquirement_alliance_fee_amount)` STRING,
    `sum(operation_amount)` STRING,
    `ticket_medio` STRING,
    `tipo_nacion` STRING,
    `tipo_propi` STRING,
    `tipo_red` STRING
)
ROW FORMAT DELIMITED
FIELDS TERMINATED BY '|' 
STORED AS TEXTFILE
LOCATION 's3://bbva-poc-migration-data/public/pg_ncib_acquiring360_aws/'
TBLPROPERTIES ('skip.header.line.count'='1');

-- ➔ Estructura para la tabla: bbva_poc_migration.seguimiento_live_aws
CREATE EXTERNAL TABLE IF NOT EXISTS bbva_poc_migration.seguimiento_live_aws (
    `area` STRING,
    `caseid` STRING,
    `chatbotid` STRING,
    `doc_sales` STRING,
    `dur_interaccion` STRING,
    `dur_total_caso` STRING,
    `dur_total_chat` STRING,
    `endtime` STRING,
    `fecha_dia` STRING,
    `id_norm` STRING,
    `interactionid` STRING,
    `isdocument` STRING,
    `nombre` STRING,
    `rango_tiempo` STRING,
    `requiresconcept` STRING,
    `role` STRING,
    `threadid` STRING,
    `timestamp` STRING,
    `timestart` STRING,
    `typologyname` STRING,
    `usercomment` STRING,
    `userevaluation` STRING,
    `userid` STRING
)
ROW FORMAT DELIMITED
FIELDS TERMINATED BY '|' 
STORED AS TEXTFILE
LOCATION 's3://bbva-poc-migration-data/public/seguimiento_live_aws/'
TBLPROPERTIES ('skip.header.line.count'='1');

CREATE EXTERNAL TABLE IF NOT EXISTS bbva_poc_migration.t_eng1_report_pqrs (
    `area` STRING,
    `caseid` STRING,
    `chatbotid` STRING,
    `doc_sales` STRING,
    `dur_interaccion` STRING,
    `dur_total_caso` STRING,
    `dur_total_chat` STRING,
    `endtime` STRING,
    `fecha_dia` STRING,
    `id_norm` STRING,
    `interactionid` STRING,
    `isdocument` STRING,
    `nombre` STRING,
    `rango_tiempo` STRING,
    `requiresconcept` STRING,
    `role` STRING,
    `threadid` STRING,
    `timestamp` STRING,
    `timestart` STRING,
    `typologyname` STRING,
    `usercomment` STRING,
    `userevaluation` STRING,
    `userid` STRING
)
ROW FORMAT DELIMITED
FIELDS TERMINATED BY '|' 
STORED AS TEXTFILE
LOCATION 's3://bbva-poc-migration-data/public/seguimiento_live_aws/'
TBLPROPERTIES ('skip.header.line.count'='1');


