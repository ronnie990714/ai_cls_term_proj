"""Apply the project migrations and provision scoped accounts on the Compose database."""
import os
from pathlib import Path

import pymysql
from pymysql.constants import CLIENT


def main():
    tables = ("bid_document_extract", "bid_document_block", "bid_document_requirement", "bid_forecast_retraining", "bid_forecast_model")
    with pymysql.connect(host=os.environ["BID_SQL_HOST"], user="root",
                         password=os.environ["BID_COMPOSE_ROOT_PASSWORD"], autocommit=True,
                         charset="utf8mb4", client_flag=CLIENT.MULTI_STATEMENTS) as conn, conn.cursor() as cursor:
        for path in sorted(Path("migrations").glob("*.sql")):
            cursor.execute(path.read_text(encoding="utf-8-sig"))
            while cursor.nextset():
                pass
            print(f"Applied {path.name}")

        for user, key in (("bid_app", "BID_COMPOSE_APP_PASSWORD"),
                          ("bid_collector", "BID_COMPOSE_COLLECTOR_PASSWORD")):
            password = os.environ[key]
            cursor.execute("CREATE USER IF NOT EXISTS %s@%s IDENTIFIED BY %s", (user, "%", password))
            cursor.execute("ALTER USER %s@%s IDENTIFIED BY %s", (user, "%", password))
        cursor.execute("GRANT SELECT ON bid.* TO 'bid_app'@'%'")
        for table in tables:
            cursor.execute(f"GRANT INSERT, UPDATE ON bid.{table} TO 'bid_app'@'%'")
        cursor.execute("GRANT SELECT, INSERT, UPDATE ON bid.* TO 'bid_collector'@'%'")
        cursor.execute("GRANT DELETE ON bid.bid_submission TO 'bid_collector'@'%'")


if __name__ == "__main__":
    main()
