import unittest
from copy import deepcopy
from datetime import date, datetime
import json
from unittest.mock import patch

from mvp.app import Company, eat_region_check, evaluation, matching_notices, qualification_summary
from mvp.checklist import match_clause, structure


class ChecklistTests(unittest.TestCase):
    def row(self, kind, quote, source="eat"):
        return {"type":kind,"quote":quote,"section":"", "structure":structure(kind,quote,source=source)}

    def match(self,row,**profile):
        return match_clause(row,Company(**profile),eat_region_check,{})

    def test_neat_region_requires_main_office_when_branch_is_excluded(self):
        row=self.row("eligibility","라. 지역제한경쟁입니다. (부산/전체) (지사투찰 허용안함)")
        self.assertEqual(self.match(row,region="부산광역시",office="main")["status"],"충족")
        self.assertEqual(self.match(row,region="부산광역시",office="branch")["status"],"미충족")
        self.assertEqual(self.match(row,region="부산광역시")["status"],"확인 필요")
        self.assertEqual(self.match(row,region="서울특별시",office="main")["status"],"미충족")

    def test_documents_preserve_after_award_deadline_and_both_proofs(self):
        row=self.row("documents","사. 산출내역서 및 계약이행보증증권은 낙찰통보 이후 3일 이내에 제출하여야 합니다.")
        both=["산출내역서","계약이행보증증권"]
        verified=self.match(row,prepared_documents=both,documents_confirmed=True)
        self.assertEqual(verified["status"],"준비 확인")
        self.assertEqual(verified["structure"]["timing"],"낙찰통보 이후 3일 이내")
        self.assertEqual(verified["structure"]["stage"],"낙찰·계약 후")
        self.assertEqual(self.match(row,prepared_documents=both[:1],documents_confirmed=True)["status"],"미준비")
        self.assertEqual(self.match(row,prepared_documents=both[:1])["status"],"확인 필요")

    def test_exceptions_are_not_automatically_confirmed(self):
        row=self.row("documents","입찰서는 제출하여야 합니다. 다만 해당 업체는 면제합니다.")
        self.assertEqual(self.match(row,prepared_documents=["전자입찰서"],documents_confirmed=True)["status"],"확인 필요")

    def test_complex_eligibility_does_not_pass_with_region_match(self):
        row=self.row("eligibility","서울지역에 사업장을 두고 영업신고증을 보유한 업체","g2b")
        self.assertEqual(self.match(row,region="서울특별시")["status"],"확인 필요")

    def test_g2b_explicit_food_license_with_attested_evidence(self):
        row=self.row("eligibility","가. 「식품위생법」에 의한 집단급식소 식품판매업등록증을 보유한 업체이어야 함.","g2b")
        self.assertEqual(self.match(row)["status"],"확인 필요")
        self.assertEqual(self.match(row,credentials_confirmed=True)["status"],"미충족")
        self.assertEqual(self.match(row,credentials_confirmed=True,certificates=["집단급식소 식품판매업"])["status"],"충족")


    def test_haccp_alternative_uses_product_and_notice_deadline(self):
        row = self.row("eligibility", "다. HACCP인증업체 또는 HACCP제품 취급업체로 참가자격을 제한합니다.(품목 : 수산 물)")
        proof = {"category":"수산물", "product":"냉동 수산물", "holder":"supplier",
                 "valid_from":"2025-01-01", "valid_until":"2026-02-18"}

        def result(changes):
            company = Company(haccp=[{**proof, **changes}], haccp_inventory_confirmed=True)
            return match_clause(row, company, eat_region_check, {}, date(2026, 2, 18))["status"]
        self.assertEqual(result({}), "충족")
        self.assertEqual(result({"category":"축산물"}), "미충족")
        self.assertEqual(result({"category":""}), "확인 필요")
        self.assertEqual(result({"valid_until":"2026-02-17"}), "미충족")

    def test_own_haccp_requirement_excludes_supplier_certificate(self):
        row = self.row("eligibility", "다. HACCP인증업체로 참가자격을 제한합니다.(품목 : 선택안함)")
        proof = {"category":"수산물", "product":"수산물", "holder":"supplier",
                 "valid_from":"2025-01-01", "valid_until":"2026-02-18"}
        company = Company(haccp=[proof], haccp_inventory_confirmed=True)
        self.assertEqual(match_clause(row, company, eat_region_check, {}, date(2026, 1, 1))["status"], "미충족")

    def test_registered_industry_and_vehicle(self):
        row = self.row("eligibility", "가. 「식품위생법」에 의한 집단급식소 식품판매업등록증을 보유한 업체이어야 함.", "g2b")
        self.assertEqual(self.match(row, licenses=[{"code":"5246"}])["status"], "충족")
        self.assertEqual(self.match(row, licenses=[{"code":"0000", "name":"집단급식소 식품판매업"}],
                                    license_inventory_confirmed=True)["status"], "미충족")
        vehicle = self.row("eligibility", "□ 납품 냉장·냉동 차량 확보 및 온도기록 관리", "g2b")
        self.assertEqual(self.match(vehicle, delivery_vehicle="none")["status"], "미충족")
        self.assertEqual(self.match(vehicle, delivery_vehicle="leased", vehicle_temperature="cold")["status"], "확인 필요")

    def test_summary_hides_passes_and_separates_submission_issues(self):
        rows = [
            {**self.row("eligibility", "검토한 조건"), "status":"충족"},
            {**self.row("documents", "전자입찰서는 제출하여야 합니다."), "status":"미준비"},
        ]
        status, issues = qualification_summary([], rows, {"truncated":False, "skipped":[]}, None)
        self.assertEqual(status, "확인한 조건 충족")
        self.assertEqual([row["type"] for row in issues], ["documents"])
        status, issues = qualification_summary([], rows, None, None)
        self.assertEqual(status, "추가 확인 필요")
        self.assertEqual([row["type"] for row in issues], ["documents", "eligibility"])


    def test_matching_list_excludes_unverified_or_conflicting_conditions(self):
        region_clause = "라. 지역제한경쟁입니다. (부산/전체) (지사투찰 허용안함)"
        def candidate(notice_id, extract, region="부산/전체", truncated=False):
            return {
                "id": notice_id, "source":"eat", "bid_closes_at":datetime(2099,1,1),
                "payload":f"<item><lmtCndtnCdDtl>{region}</lmtCndtnCdDtl></item>",
                "evidence_id":extract, "truncated":truncated, "skipped_json":"[]",
            }

        def requirement(extract, text):
            clause = self.row("eligibility",text)
            return {"extract_id":extract, "type":"eligibility", "section":"",
                    "quote":text, "structured_json":json.dumps(clause["structure"])}

        notices = [candidate(1,11), candidate(2,12), candidate(3,None),
                   candidate(4,14,"서울/전체"), candidate(5,15,truncated=True)]
        clauses = [requirement(i,region_clause) for i in (11,12,14,15)]
        clauses.append(requirement(12,"납품 실적을 별도로 확인합니다."))
        company = Company(region="부산광역시",office="main")
        with patch("mvp.app.rows",side_effect=deepcopy([notices,clauses])):
            result = matching_notices(company,q="",source="eat",page=1)
        self.assertEqual([item["id"] for item in result["items"]],[1])
        self.assertEqual(result["items"][0]["qualification_status"],"확인한 조건 충족")
        self.assertEqual(result["total"],1)
        self.assertEqual(result["excluded_pending"],3)

        with patch("mvp.app.rows",side_effect=deepcopy([notices,clauses])):
            result = matching_notices(company,q="",source="eat",page=1,include_pending=True)
        self.assertEqual([item["id"] for item in result["items"]],[1,2,3,5])
        self.assertEqual(result["included_pending"],3)
        self.assertEqual(result["items"][1]["pending_reasons"],["자격 조건"])
        self.assertEqual(result["items"][2]["pending_reasons"],["공고문 확인"])

    def test_province_wide_eat_requirement_is_independent_of_other_entries(self):
        for province in ("경기도", "경기"):
            for locality in ("", "수원시"):
                profile = Company(region=province,locality=locality)
                self.assertEqual(eat_region_check("경기/전체",profile)[0],"충족")
                self.assertEqual(eat_region_check("전남광주 / 순천시, 경기 / 전체",profile)[0],"충족")
        self.assertEqual(eat_region_check("경기/전체",Company(region="서울특별시"))[0],"미충족")
        self.assertEqual(eat_region_check("경기/전체, 전남광주/순천시",Company(region="전라남도"))[0],"확인 필요")
        self.assertEqual(eat_region_check("경기/성남시",Company(region="경기도"))[0],"확인 필요")

    def test_eat_unselected_qualification_does_not_drop_actual_conditions(self):
        notice = {"source":"eat"}
        self.assertEqual(evaluation(notice,{"qlfcLmtItmCd":"선택 안함"},Company()),[])
        checks = evaluation(notice,{"qlfcLmtItmCd":"선택안함, 수요기관별  1개 식품군에만 입찰 가능",
                                    "etcQlfcLmtCn":"오전 9시까지 납품"},Company())
        self.assertEqual([check["label"] for check in checks],["수요기관별 식품군 중복 입찰","기타 자격 조건"])
        self.assertTrue(all(check["state"]=="확인 필요" for check in checks))
