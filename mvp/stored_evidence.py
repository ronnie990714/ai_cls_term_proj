"""Persist source text and evidence independently of interactive reviews."""
import hashlib
import json
import re

from mvp import notice_document

PARSER_VERSION = 1


def latest(cursor, notice_id, raw_id):
    cursor.execute("""
        SELECT id, source_kind, skipped_json, truncated, extracted_at
        FROM bid_document_extract
        WHERE notice_id=%s AND notice_raw_id=%s AND parser_version=%s
        ORDER BY id DESC LIMIT 1
    """, (notice_id, raw_id, PARSER_VERSION))
    result = cursor.fetchone()
    if not result:
        return None
    extract_id = result.pop("id")
    cursor.execute("""
        SELECT r.kind AS type, r.clause_label AS section, r.quotation AS quote,
               b.filename AS file, b.location, b.source_url AS url
        FROM bid_document_requirement r JOIN bid_document_block b
          ON b.extract_id=r.extract_id AND b.block_no=r.block_no
        WHERE r.extract_id=%s ORDER BY r.sequence_no
    """, (extract_id,))
    result["items"] = cursor.fetchall()
    result["skipped"] = json.loads(result.pop("skipped_json"))
    result.update(extract_id=extract_id, truncated=bool(result["truncated"]))
    return result


def prepare(raw, upload, filename, notice_no):
    blocks, skipped, truncated = notice_document.source_blocks(raw, upload, filename)
    if upload:
        identifier = re.compile(r"(?<![A-Z0-9-])" + re.escape(notice_no.upper()) + r"(?![A-Z0-9-])")
        if not notice_no or not any(identifier.search(re.sub(r"\s+", "", b["text"]).upper()) for b in blocks):
            raise notice_document.DocumentError("첨부 원문에 선택한 공고번호가 확인되지 않습니다.")
    items = notice_document.scan_sections(blocks, limit=None, include_block=True)
    return blocks, skipped, truncated, items


def save(cursor, notice_id, raw_id, upload, prepared):
    blocks, skipped, truncated, items = prepared
    digest = hashlib.sha256(json.dumps([bool(upload), blocks, skipped, truncated],
                                       ensure_ascii=False, sort_keys=True).encode()).digest()
    cursor.execute("""
        INSERT INTO bid_document_extract
            (notice_id, notice_raw_id, parser_version, content_hash, source_kind, skipped_json, truncated)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE id=LAST_INSERT_ID(id)
    """, (notice_id, raw_id, PARSER_VERSION, digest, "upload" if upload else "official",
          json.dumps(skipped, ensure_ascii=False), truncated))
    extract_id = cursor.lastrowid
    if cursor.rowcount != 1:
        return extract_id
    cursor.executemany("""
        INSERT INTO bid_document_block (extract_id,block_no,filename,location,source_url,source_text)
        VALUES (%s,%s,%s,%s,%s,%s)
    """, [(extract_id,b["id"],b["file"],b["location"],b["url"],b["text"]) for b in blocks])
    if items:
        cursor.executemany("""
            INSERT INTO bid_document_requirement (extract_id,sequence_no,block_no,kind,clause_label,quotation)
            VALUES (%s,%s,%s,%s,%s,%s)
        """, [(extract_id,i,item["block"],item["type"],item["section"],item["quote"])
              for i,item in enumerate(items, 1)])
    return extract_id
