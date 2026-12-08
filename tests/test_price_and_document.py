import unittest

from mvp.notice_document import scan_sections, validate_evidence
from mvp.price_basis import g2b_reference


class PriceBasisTests(unittest.TestCase):
    def test_unit_uses_posted_item_price_not_total(self):
        notice = {"title": "급식 식재료 단가입찰", "estimated_price": "68454545"}
        raw = {"prdctQty": "60000", "prdctUnit": "kg", "prdctUprc": "1255",
               "purchsObjPrdctList": "[1^5016151201^물엿]"}
        reference = g2b_reference(notice, raw)
        self.assertEqual(reference[:3], ("unit", "kg", 1255))

    def test_total_uses_estimated_total(self):
        notice = {"title": "식재료 총액계약", "estimated_price": "80000000"}
        raw = {"prdctQty": "1", "prdctUnit": "식", "prdctUprc": "88000000"}
        self.assertEqual(g2b_reference(notice, raw)[:3], ("total", None, 80000000))

    def test_ambiguous_price_is_withheld(self):
        notice = {"title": "도시락 납품업체 선정", "estimated_price": "64305455"}
        raw = {"prdctQty": "1", "prdctUnit": "개", "prdctUprc": "64305455"}
        self.assertIsNone(g2b_reference(notice, raw))
        raw["prdctUnit"] = "식"
        self.assertIsNone(g2b_reference(notice, raw))
        notice["title"] = "총액입찰 및 단가계약"
        self.assertIsNone(g2b_reference(notice, raw))


class DocumentEvidenceTests(unittest.TestCase):
    block = {
        "id": 1, "file": "공고문.txt", "location": "본문", "url": None,
        "text": "1. 참가자격\n가. 해당 업종의 영업신고를 마친 업체\n2. 제출서류\n가. 사업자등록증 사본 1부 제출",
    }

    def test_both_evidence_groups_cite_source(self):
        result = scan_sections([self.block])
        self.assertEqual({item["type"] for item in result}, {"eligibility", "documents"})
        self.assertTrue(all(item["quote"] in self.block["text"] and item["section"] for item in result))

    def test_parenthetical_continuation_is_not_a_new_bullet(self):
        sample = dict(self.block, text="3. 입찰참가자격\n나. 농수산물 관련 법령(식품위생법\n등) 위반으로 행정처분을 받은 업체는 참가할 수 없습니다.")
        items = scan_sections([sample])
        self.assertEqual(len(items), 1)
        self.assertIn("법령(식품위생법 등) 위반으로", items[0]["quote"])

    def test_rejects_invented_quote_and_section(self):
        proposals = [
            {"type": "documents", "block": 1, "section": "4. 존재하지 않는 조항",
             "quote": "사업자등록증 사본 1부 제출"},
            {"type": "documents", "block": 1, "section": "", "quote": "존재하지 않는 서류를 반드시 제출"},
        ]
        result = validate_evidence(proposals, [self.block])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["section"], "")


if __name__ == "__main__":
    unittest.main()
