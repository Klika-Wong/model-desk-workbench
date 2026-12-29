"""Keep stance, source scope, and verbatim citations stable across model formatting."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from evidence_question import ask, available
from reference_windows import document
from v6_store import V6Store


class EvidenceQuestionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve(strict=True)
        # Exercise the real upgrade gate against a synthetic installed host.
        # model_turn remains mocked, independent of the user's CLI or login.
        self.store = V6Store(self.root, hosts_override={"codex": True})
        self.store.upsert_model(dict(id="test-cloud", host="codex", model="gpt-5.6-luna", tier="fast", default_effort="low"))
        self.args = dict(modelId="test-cloud", question="松桥项目的件如何处置？\n目录：松桥记录.md，处理办法.md")
        self.fact = self.source("fact", "松桥记录.md", "松桥：归档类型为复评材料。")
        self.rule = self.source("rule", "处理办法.md", "复评材料应交由复核组登记。")

    @patch("evidence_question.model_turn")
    def test_local_steward_excluded_from_catalog_and_direct_requests(self, turn):
        self.assertTrue(any(c["id"] == "local-ds7b" for c in self.store.pool()["entries"]))
        self.assertTrue(any(c["id"] == "test-cloud" for c in available(self.store)))
        self.assertFalse(any(c["host"] == "local" for c in available(self.store)))
        self.args["modelId"] = "local-ds7b"
        with self.assertRaisesRegex(ValueError, "请选择"):
            self.run_question()
        turn.assert_not_called()

    def source(self, role, name, content):
        path = self.root/name
        path.write_text(content, encoding="utf8")
        data = dict(source="project", relative=name)
        data["version"] = document(self.root, self.root, data, for_agent=True)[1]
        self.args[role] = data
        return path

    def run_question(self):
        return ask(self.root, self.store, self.args)

    @patch("evidence_question.model_turn", return_value='{"facts":[1],"rules":[1],"checks":[{"fact":1,"quote":"复评材料","rule":1}],"result":["交由复核组登记"],"missing":[]}')
    def test_filename_in_question_and_paraphrased_condition(self, turn):
        result = self.run_question()
        self.assertEqual(result["status"], "answered")
        self.assertEqual(result["answer"], "交由复核组登记")
        self.assertEqual([e["title"] for e in result["evidence"]], ["松桥记录.md","处理办法.md"])
        turn.assert_called_once()

    @patch("evidence_question.model_turn")
    def test_default_only_never_reaches_answer_model(self, turn):
        self.source("rule", "处理办法.md", "普通材料存入收件箱。")
        self.assertEqual(self.run_question()["status"], "insufficient")
        turn.assert_not_called()

    @patch("evidence_question.model_turn", return_value='{"facts":[3],"rules":[1],"checks":[{"fact":3,"quote":"复评材料","rule":1}],"result":["交由复核组登记"],"missing":[]}')
    def test_unread_line_cannot_be_cited(self, _turn):
        self.assertEqual(self.run_question()["status"], "insufficient")

    @patch("evidence_question.model_turn")
    def test_stale_reference_aborts_before_inference(self, turn):
        self.fact.write_text("已变更",encoding="utf8")
        with self.assertRaisesRegex(ValueError,"已更新"):
            self.run_question()
        turn.assert_not_called()

    @patch("evidence_question.model_turn", return_value='{"facts":[1,47],"rules":[1],"checks":[{"fact":47,"quote":"甲签","rule":1}],"result":["内库"],"missing":[]}')
    def test_exact_identifier_chain_includes_root_and_followup(self, turn):
        content = ["松桥：材料类型为复评材料，编号 PX-51。"] + ["占位记录。" * 10] * 44
        content += ["编号 PX-511 位于外库。", "编号 PX-51 取得甲签。"]
        self.source("fact","松桥记录.md","\n".join(content))
        self.source("rule","处理办法.md","复评材料取得甲签后存入内库。")
        result = self.run_question()
        self.assertEqual(result["answer"],"内库")
        self.assertEqual([(e["role"],e["line"]) for e in result["evidence"]],
                         [("fact",1),("fact",47),("rule",1)])

    @patch("evidence_question.model_turn", return_value='{"facts":[1],"rules":[1],"checks":[],"result":[],"missing":["缺少松桥的批准记录"]}')
    def test_missing_names_item_and_keeps_known_lines(self, turn):
        result = self.run_question()
        self.assertEqual(result["missing"],["缺少松桥的批准记录"])
        self.assertTrue(result["evidence"])
        self.assertEqual(result["status"],"insufficient")

    def test_excluded_row_is_visible_but_never_proves_a_condition(self):
        from evidence_question import decide, linked_facts
        facts={1:"编号 AB-7 的标志为红。",2:"编号 AB-70 的标志为绿。"}
        self.assertEqual(list(linked_facts(facts,"AB-7")),[1])
        pages=[dict(role="fact",title="记录",version="v",lines={str(n):s for n,s in facts.items()}),
               dict(role="rule",title="细则",version="w",lines={"1":"按核对状态归档。"})]
        choice=dict(facts=[1],rules=[1],checks=[],result=[],missing=["AB-7 缺核对状态；AB-70 属于其他记录。"])
        result=decide(choice,pages,"AB-7")
        self.assertEqual(result["evidence"][1]["purpose"],"excluded")
        choice.update(missing=[],result=["归档"],excluded=[2],checks=[dict(fact=2,quote="绿",rule=1)])
        self.assertEqual(decide(choice,pages,"AB-7")["status"],"insufficient")

    def test_single_deciding_document_cannot_be_replaced_by_a_date(self):
        from evidence_question import decide
        pages=[dict(role="fact",title="记录",version="v",lines={"3":"松桥：档号 AB-52。"}),
               dict(role="rule",title="细则",version="w",lines={"2":"冲突时以该档号的确认函指定版本。"})]
        choice=dict(facts=[3],rules=[2],checks=[],result=[],missing=["档号 AB-52 的日期或确认函"])
        result=decide(choice,pages,"松桥")
        self.assertEqual(result["missing"],["松桥（AB-52）缺少条款要求的确认函。"])

    def test_auto_uses_only_verified_material_for_all_missing_fields(self):
        import json
        self.args["modelId"]="auto"
        data=["松桥：归档类型为复评材料，档号 ZL-7，见回执《香柏卷》。"]+["无关页序。" * 12]*30
        self.source("rule","处理办法.md","复评材料按复核色标分配，松青送至内库。")
        def gap(fields):
            return json.dumps(dict(facts=[1],rules=[1],checks=[],result=[],missing=fields,
                                   needs=[dict(role="fact",field=f) for f in fields]),ensure_ascii=False)
        result=json.dumps(dict(facts=[1,32],rules=[1],checks=[dict(fact=32,rule=1,quote="松青")],
                               result=["内库"],missing=[]),ensure_ascii=False)
        for extra,fields,expected in [
            ("回执《香柏卷》：复核色标为松青。",["复核色标"],2),
            ("回执《香柏卷乙》：复核色标为松青。",["复核色标"],1),
            ("回执《香柏卷》：复核色标为待补。",["复核色标"],1),
            ("回执《香柏卷》：复核色标为松青。",["复核色标","复核日期"],1)]:
            with self.subTest(extra=extra,fields=fields):
                self.source("fact","松桥记录.md","\n".join(data+[extra]))
                with patch("evidence_question.model_turn",side_effect=[gap(fields),result]) as turn:
                    answer=self.run_question()
                self.assertEqual(turn.call_count,expected)
                self.assertEqual(answer["status"],"answered" if expected==2 else "insufficient")
                if expected==2:
                    self.assertEqual(answer["mode"],"review")
                    self.assertTrue(any(row["line"]==32 for row in answer["evidence"]))
                    self.assertEqual([call.args[1]["tier"] for call in turn.call_args_list], ["fast", "flagship"])
                    # The same complete packet must not get a second turn on an unavailable host.
                    with patch.object(self.store, "hosts_override", {}), \
                            patch("evidence_question.model_turn", return_value=gap(fields)) as offline:
                        blocked = self.run_question()
                    offline.assert_called_once()
                    self.assertEqual(blocked["status"], "insufficient")
                    self.assertIn("高档暂不可用", blocked["answer"])

    def test_disabling_low_never_promotes_high_to_default(self):
        self.store.upsert_model(dict(id="test-cloud",host="codex",model="gpt-5.6-luna",enabled=False))
        self.args.pop("modelId")
        with patch("evidence_question.model_turn") as turn,self.assertRaisesRegex(ValueError,"分步取证模型"):
            self.run_question()
        turn.assert_not_called()

    @patch("evidence_question.model_turn", return_value='{"facts":[1],"rules":[1],"checks":[{"fact":1,"quote":"复评材料","rule":1}],"result":["交由复核组登记"],"missing":[]}')
    def test_generic_project_suffix_uses_actual_register_label(self, turn):
        self.source("fact","松桥项目记录.md","松桥：归档类型为复评材料。")
        self.assertEqual(self.run_question()["answer"],"交由复核组登记")

    def test_appendix_for_other_grade_is_not_an_upgrade(self):
        import json
        self.args.update(modelId="auto",question="松桥项目该用哪种垫片？")
        self.source("fact","松桥记录.md","松桥：材料类型为展柜，档号 AB-20，规格为乙。")
        gap=["无关目录行。"*10]*35
        for grade,expected_calls in [("甲",1),("乙",2)]:
            self.source("rule","规则.md","\n".join(["展柜垫片按附表《东面册》确定。"]+gap+
                         [f"附表《东面册》：规格为{grade}的应采用软垫。"]))
            answer=dict(facts=[1],rules=[1],checks=[],missing=["缺少批号","缺少东面册的垫片对照"],result=[],
                        needs=[dict(role="fact",field="批号"),dict(role="rule",field="东面册")])
            verified=dict(facts=[1],rules=[1,37],checks=[dict(fact=1,quote="规格为乙",rule=37)],missing=[],result=["软垫"])
            with patch("evidence_question.model_turn",side_effect=[json.dumps(answer),json.dumps(verified)]) as turn:
                result=self.run_question()
            self.assertEqual(turn.call_count,expected_calls)
            if grade=="乙":
                self.assertEqual(result["answer"],"软垫")
