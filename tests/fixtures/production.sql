-- 生産管理DB テーブル定義（テスト用）
/* 品目マスタ; セミコロンを含むコメント */
CREATE TABLE IF NOT EXISTS public."item" (
    item_code   varchar(20) NOT NULL PRIMARY KEY,
    item_name   VARCHAR(100) NOT NULL,
    unit_price  numeric(10, 2) DEFAULT 0,
    note        text DEFAULT 'a;b'
);

CREATE TABLE production_order (
    order_no    integer NOT NULL,
    item_code   varchar(20) NOT NULL,
    status      varchar(10) NOT NULL DEFAULT '発行済' COMMENT '状態区分',
    qty         integer,
    created_at  timestamp with time zone DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT pk_production_order PRIMARY KEY (order_no),
    CONSTRAINT fk_item FOREIGN KEY (item_code) REFERENCES item (item_code) ON DELETE CASCADE,
    CHECK (qty >= 0)
) ENGINE=InnoDB COMMENT='製造指図';

CREATE TABLE lot (
    lot_no   integer,
    order_no integer
);
ALTER TABLE lot ADD CONSTRAINT pk_lot PRIMARY KEY (lot_no);
ALTER TABLE lot ADD CONSTRAINT fk_lot_order FOREIGN KEY (order_no) REFERENCES production_order (order_no);
CREATE UNIQUE INDEX ux_item_name ON item (item_name);
COMMENT ON TABLE lot IS 'ロット';
COMMENT ON COLUMN lot.order_no IS '製造指図番号';

CREATE VIEW v_open_order AS SELECT * FROM production_order WHERE status = '発行済';

DELIMITER $$
CREATE PROCEDURE sp_close_order(IN p_no INT)
BEGIN
    UPDATE production_order SET status = '完了' WHERE order_no = p_no;
    IF p_no > 0 THEN
        DELETE FROM lot WHERE order_no = p_no;
    END IF;
END$$
DELIMITER ;

INSERT INTO item (item_code, item_name) VALUES ('A-1', 'ボルト; M8');
INSERT INTO item (item_code, item_name) VALUES ('A-2', 'ナット');

CREATE TABLE stock (
    item_code varchar(20) NOT NULL REFERENCES item(item_code),
    qty integer NOT NULL
);
