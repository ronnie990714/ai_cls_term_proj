"""Structure older source-verified clauses already stored in MariaDB."""
import argparse
import json

from mvp.app import connect_db
from mvp.checklist import structure


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notice-id",type=int,action="append")
    parser.add_argument("--refresh",action="store_true")
    args=parser.parse_args()
    match = ""
    params = ()
    if args.notice_id:
        match = " AND n.id IN (" + ",".join(["%s"]*len(args.notice_id)) + ")"
        params = tuple(args.notice_id)
    with connect_db() as conn,conn.cursor() as cursor:
        pending = "" if args.refresh else " AND r.structured_json IS NULL"
        cursor.execute("""
            SELECT r.extract_id,r.sequence_no,r.kind,r.quotation,r.clause_label,n.source
            FROM bid_document_requirement r JOIN bid_document_extract e ON e.id=r.extract_id
            JOIN bid_notice n ON n.id=e.notice_id WHERE 1=1
        """ + pending + match,params)
        items=cursor.fetchall()
        if items:
            cursor.executemany("""
                UPDATE bid_document_requirement SET structured_json=%s
                WHERE extract_id=%s AND sequence_no=%s
            """,[(json.dumps(structure(row["kind"],row["quotation"],row["clause_label"],row["source"]),ensure_ascii=False),
                  row["extract_id"],row["sequence_no"]) for row in items])
        conn.commit()
        print(f"Structured {len(items)} stored clauses")


if __name__=="__main__":
    main()
