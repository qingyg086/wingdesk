-- WingDesk schema for a new, empty database.
CREATE DATABASE IF NOT EXISTS wingdesk DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
USE wingdesk;

-- ---------------------------------------------------------------- 用户
CREATE TABLE users (
    user_id     VARCHAR(32)  NOT NULL,
    first_name  VARCHAR(64)  NOT NULL,
    last_name   VARCHAR(64)  NOT NULL,
    email       VARCHAR(128) NOT NULL,
    dob         DATE         NOT NULL,
    address1    VARCHAR(128) NOT NULL,
    address2    VARCHAR(128) NOT NULL,
    city        VARCHAR(64)  NOT NULL,
    country     VARCHAR(64)  NOT NULL,
    state       VARCHAR(32)  NOT NULL,
    zip         VARCHAR(16)  NOT NULL,
    membership  VARCHAR(16)  NOT NULL COMMENT 'regular / silver / gold',
    membership_zh VARCHAR(16) GENERATED ALWAYS AS (CASE membership WHEN 'regular' THEN '普通会员' WHEN 'silver' THEN '银卡会员' WHEN 'gold' THEN '金卡会员' END) VIRTUAL,
    PRIMARY KEY (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE payment_methods (
    payment_id  VARCHAR(32)   NOT NULL,
    user_id     VARCHAR(32)   NOT NULL,
    seq         INT           NOT NULL COMMENT '在用户档案 payment_methods 里的顺序',
    source      VARCHAR(16)   NOT NULL COMMENT 'credit_card / gift_card / certificate',
    brand       VARCHAR(16)   NULL     COMMENT '仅 credit_card',
    last_four   CHAR(4)       NULL     COMMENT '仅 credit_card',
    amount      DECIMAL(10,2) NULL     COMMENT '仅 gift_card / certificate：余额',
    status      VARCHAR(16)   NOT NULL DEFAULT 'active',
    source_zh VARCHAR(16) GENERATED ALWAYS AS (CASE source WHEN 'credit_card' THEN '信用卡' WHEN 'gift_card' THEN '礼品卡' WHEN 'certificate' THEN '旅行代金券' END) VIRTUAL,
    PRIMARY KEY (payment_id),
    KEY idx_pm_user (user_id, seq),
    CONSTRAINT fk_pm_user FOREIGN KEY (user_id) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE saved_passengers (
    id          INT          NOT NULL AUTO_INCREMENT,
    user_id     VARCHAR(32)  NOT NULL,
    first_name  VARCHAR(64)  NOT NULL,
    last_name   VARCHAR(64)  NOT NULL,
    dob         DATE         NOT NULL,
    PRIMARY KEY (id),
    KEY idx_sp_user (user_id),
    CONSTRAINT fk_sp_user FOREIGN KEY (user_id) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- ---------------------------------------------------------------- 机场与航班
CREATE TABLE airports (
    code     CHAR(3)      NOT NULL,
    seq      INT          NOT NULL,
    city     VARCHAR(64)  NOT NULL,
    city_zh  VARCHAR(32)  NOT NULL,
    name_en  VARCHAR(128) NOT NULL,
    name_zh  VARCHAR(64)  NOT NULL,
    PRIMARY KEY (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- 航班"模板"：每个航班号固定的航线和计划时刻
CREATE TABLE flights (
    flight_number                VARCHAR(8)  NOT NULL,
    origin                       CHAR(3)     NOT NULL,
    destination                  CHAR(3)     NOT NULL,
    scheduled_departure_time_est VARCHAR(11) NOT NULL COMMENT 'HH:MM:SS',
    scheduled_arrival_time_est   VARCHAR(11) NOT NULL COMMENT 'HH:MM:SS，带 +1 表示次日到达',
    PRIMARY KEY (flight_number),
    KEY idx_flights_od (origin, destination),
    CONSTRAINT fk_flights_origin FOREIGN KEY (origin) REFERENCES airports (code),
    CONSTRAINT fk_flights_dest   FOREIGN KEY (destination) REFERENCES airports (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- 航班"实例"：某航班号在某一天的状态。不同状态带的字段不同，不适用的列为 NULL：
--   available            -> seats_* / price_*
--   on time / delayed    -> estimated_departure / estimated_arrival
--   flying               -> actual_departure / estimated_arrival
--   landed               -> actual_departure / actual_arrival
--   cancelled            -> 只有 status
CREATE TABLE flight_instances (
    flight_number                VARCHAR(8)  NOT NULL,
    date                         DATE        NOT NULL COMMENT '出发日期，国内航班按北京时间，美国航班按固定 EST',
    status                       VARCHAR(16) NOT NULL,
    status_zh VARCHAR(16) GENERATED ALWAYS AS (CASE status WHEN 'available' THEN '可预订' WHEN 'on time' THEN '准点' WHEN 'delayed' THEN '延误' WHEN 'flying' THEN '飞行中' WHEN 'landed' THEN '已降落' WHEN 'cancelled' THEN '已取消' END) VIRTUAL,
    seats_basic_economy          INT         NULL,
    seats_economy                INT         NULL,
    seats_business               INT         NULL,
    price_basic_economy          INT         NULL,
    price_economy                INT         NULL,
    price_business               INT         NULL,
    actual_departure_time_est    DATETIME    NULL,
    actual_arrival_time_est      DATETIME    NULL,
    estimated_departure_time_est DATETIME    NULL,
    estimated_arrival_time_est   DATETIME    NULL,
    PRIMARY KEY (flight_number, date),
    KEY idx_fi_date_status (date, status),
    CONSTRAINT fk_fi_flight FOREIGN KEY (flight_number) REFERENCES flights (flight_number)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- ---------------------------------------------------------------- 订单
CREATE TABLE reservations (
    reservation_id   CHAR(6)     NOT NULL,
    user_id          VARCHAR(32) NOT NULL,
    user_seq         INT         NOT NULL COMMENT '在用户档案 reservations 列表里的顺序',
    origin           CHAR(3)     NOT NULL,
    destination      CHAR(3)     NOT NULL,
    flight_type      VARCHAR(16) NOT NULL COMMENT 'one_way / round_trip',
    cabin            VARCHAR(16) NOT NULL COMMENT 'basic_economy / economy / business',
    created_at       DATETIME    NOT NULL,
    total_baggages   INT         NOT NULL,
    nonfree_baggages INT         NOT NULL,
    insurance        VARCHAR(3)  NOT NULL COMMENT 'yes / no',
    status           VARCHAR(16) NOT NULL DEFAULT 'active',
    flight_type_zh VARCHAR(16) GENERATED ALWAYS AS (CASE flight_type WHEN 'one_way' THEN '单程' WHEN 'round_trip' THEN '往返' END) VIRTUAL,
    cabin_zh VARCHAR(16) GENERATED ALWAYS AS (CASE cabin WHEN 'basic_economy' THEN '基础经济舱' WHEN 'economy' THEN '经济舱' WHEN 'business' THEN '商务舱' END) VIRTUAL,
    insurance_zh VARCHAR(8) GENERATED ALWAYS AS (CASE insurance WHEN 'yes' THEN '已购买' WHEN 'no' THEN '未购买' END) VIRTUAL,
    status_zh VARCHAR(16) GENERATED ALWAYS AS (CASE status WHEN 'active' THEN '有效' WHEN 'cancelled' THEN '已取消' END) VIRTUAL,
    PRIMARY KEY (reservation_id),
    KEY idx_res_user (user_id, user_seq),
    CONSTRAINT fk_res_user FOREIGN KEY (user_id) REFERENCES users (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE reservation_flights (
    reservation_id CHAR(6)    NOT NULL,
    seq            INT        NOT NULL,
    flight_number  VARCHAR(8) NOT NULL,
    date           DATE       NOT NULL,
    origin         CHAR(3)    NOT NULL,
    destination    CHAR(3)    NOT NULL,
    price          INT        NOT NULL COMMENT '下单时的单人价格',
    PRIMARY KEY (reservation_id, seq),
    KEY idx_rf_flight (flight_number, date),
    CONSTRAINT fk_rf_res FOREIGN KEY (reservation_id) REFERENCES reservations (reservation_id),
    CONSTRAINT fk_rf_fi  FOREIGN KEY (flight_number, date) REFERENCES flight_instances (flight_number, date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE reservation_passengers (
    reservation_id CHAR(6)     NOT NULL,
    seq            INT         NOT NULL,
    first_name     VARCHAR(64) NOT NULL,
    last_name      VARCHAR(64) NOT NULL,
    dob            DATE        NOT NULL,
    PRIMARY KEY (reservation_id, seq),
    CONSTRAINT fk_rp_res FOREIGN KEY (reservation_id) REFERENCES reservations (reservation_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- 退款用负数冲正。
CREATE TABLE payment_history (
    id             INT           NOT NULL AUTO_INCREMENT,
    reservation_id CHAR(6)       NOT NULL,
    payment_id     VARCHAR(32)   NOT NULL,
    amount         DECIMAL(10,2) NOT NULL,
    PRIMARY KEY (id),
    KEY idx_ph_res (reservation_id),
    CONSTRAINT fk_ph_res FOREIGN KEY (reservation_id) REFERENCES reservations (reservation_id),
    CONSTRAINT fk_ph_pm  FOREIGN KEY (payment_id) REFERENCES payment_methods (payment_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE write_operations (
    operation_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    user_id VARCHAR(32) NOT NULL,
    action VARCHAR(48) NOT NULL,
    fingerprint CHAR(64) NOT NULL,
    result MEDIUMTEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY by_owner (user_id, created_at),
    FOREIGN KEY (user_id) REFERENCES users(user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- 订单改签或取消时受影响的航段。改签会替换 reservation_flights，这里保留补偿依据。
CREATE TABLE IF NOT EXISTS flight_disruptions (
    reservation_id CHAR(6)     NOT NULL,
    flight_number  VARCHAR(8)  NOT NULL,
    date           DATE        NOT NULL,
    kind           VARCHAR(16) NOT NULL COMMENT 'delayed / cancelled',
    PRIMARY KEY (reservation_id, flight_number, date),
    CONSTRAINT fk_fd_res FOREIGN KEY (reservation_id) REFERENCES reservations (reservation_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- 每个订单最多补偿一次，由主键保证。
CREATE TABLE IF NOT EXISTS compensations (
    reservation_id CHAR(6)       NOT NULL,
    payment_id     VARCHAR(32)   NOT NULL,
    amount         DECIMAL(10,2) NOT NULL,
    PRIMARY KEY (reservation_id),
    CONSTRAINT fk_comp_res FOREIGN KEY (reservation_id) REFERENCES reservations (reservation_id),
    CONSTRAINT fk_comp_pm  FOREIGN KEY (payment_id) REFERENCES payment_methods (payment_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE auth_accounts (
    user_id VARCHAR(32) PRIMARY KEY,
    password_hash VARCHAR(200) NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    FOREIGN KEY (user_id) REFERENCES users(user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE auth_sessions (
    token_hash CHAR(64) PRIMARY KEY,
    user_id VARCHAR(32) NOT NULL,
    expires_at DATETIME NOT NULL,
    last_seen DATETIME NOT NULL,
    KEY expiry (expires_at),
    FOREIGN KEY (user_id) REFERENCES auth_accounts(user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE auth_attempts (
    bucket CHAR(64) PRIMARY KEY,
    attempts INT NOT NULL,
    reset_at DATETIME NOT NULL,
    KEY expiry (reset_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
