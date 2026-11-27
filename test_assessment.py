import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import assessment as a

HERE = Path(__file__).parent


class ResearchAssessmentTests(unittest.TestCase):
    def setUp(self):
        self.profile = dict(
            interests="wetlands; amphibian ecology",
            methods="field surveys",
            country="United Kingdom",
            institution="Example University",
            role="Research fellow",
            stage="Early career",
            applicant_role="Principal investigator",
        )
        self.call = dict(
            title="Wetlands research",
            summary="Understand wetland ecology and amphibian population change.",
            eligibility="The lead applicant must be based in the UK.",
            url="",
            amount=10000,
            currency="GBP",
            basis="annual",
            duration=24,
        )

    def test_relevance_and_eligibility_independent(self):
        result = a.assess(self.call, self.profile | {"country": "France"})
        self.assertEqual(result["fit"], "Direct topic overlap")
        self.assertEqual(result["eligibility"], "Ineligible")
        self.assertIn("France", " ".join(result["checks"]))

    def test_country_rule_never_disqualifies_collaborators_or_exceptions(self):
        collaborator = self.profile | {
            "country": "France",
            "applicant_role": "Collaborator",
        }
        self.assertNotEqual(
            a.assess(self.call, collaborator)["eligibility"], "Ineligible"
        )
        conditional = self.call | {
            "eligibility": self.call["eligibility"]
            + " However, international leads may apply jointly."
        }
        self.assertNotEqual(
            a.assess(conditional, self.profile | {"country": "France"})["eligibility"],
            "Ineligible",
        )

    def test_ambiguous_country_is_unresolved(self):
        r = a.assess(self.call, self.profile | {"country": "UK / Canada"})
        self.assertNotEqual(r["eligibility"], "Ineligible")
        self.assertIn("UK / Canada", " ".join(r["missing"]))

    def test_missing_or_inclusive_conditions(self):
        self.assertEqual(
            a.assess(self.call | {"eligibility": ""}, self.profile)["eligibility"],
            "Insufficient information",
        )
        inclusive = self.call | {
            "eligibility": "Researchers at any career stage in any country may apply."
        }
        self.assertEqual(
            a.assess(inclusive, self.profile)["eligibility"], "Appears eligible"
        )
        self.assertNotEqual(
            a.assess(
                inclusive
                | {"eligibility": inclusive["eligibility"] + " By invitation only."},
                self.profile,
            )["eligibility"],
            "Appears eligible",
        )

    def test_stage_requires_explicit_profile_answer(self):
        call = self.call | {
            "eligibility": "Lead applicants must be established researchers."
        }
        self.assertEqual(a.assess(call, self.profile)["eligibility"], "Ineligible")
        self.assertNotEqual(
            a.assess(
                call, self.profile | {"stage": "", "publications": "100 publications"}
            )["eligibility"],
            "Ineligible",
        )

    def test_publication_is_not_host_or_career_evidence(self):
        outcome = a.assess(
            self.call,
            {
                "publications": "Research Fellow; United Kingdom; seven papers on wetlands."
            },
        )
        self.assertEqual(outcome["eligibility"], "Insufficient information")
        self.assertIn("host", " ".join(outcome["missing"]))

    def test_excluded_source_topics_and_annual_amount(self):
        self.assertEqual(
            a.assess(self.call, self.profile | {"excluded": "wetlands"})["fit"],
            "Excluded topic",
        )
        ideas = a.ideas(self.call, self.profile)
        self.assertEqual([i["kind"] for i in ideas], list(a.KINDS))
        self.assertTrue(all("annual figure" in i["scope"] for i in ideas))
        self.assertEqual(len({i["question"] for i in ideas}), 3)
        programme = a.ideas(self.call | {"basis": "programme"}, self.profile)
        self.assertIn("programme-wide", programme[0]["scope"])

    def test_examples_have_nine_distinct_complete_designs(self):
        examples = json.loads((HERE / "examples.json").read_text())
        profile = json.loads((HERE / "example_profile.json").read_text())
        ideas = [idea for call in examples for idea in a.ideas(call, profile)]
        self.assertEqual(len({i["question"] for i in ideas}), 9)
        for idea in ideas:
            self.assertEqual(set(idea), set(a.FIELDS))
            self.assertTrue(all(idea.values()))
            self.assertIn("Profile", idea["grounding"])
        unrelated = a.ideas(examples[0], self.profile)
        self.assertFalse(any("memory" in i["question"] for i in unrelated))

    def test_requires_background_and_live_feedback(self):
        with self.assertRaises(a.IdeaError):
            a.ideas(self.call, {"equipment": "scanner"})
        with self.assertRaises(a.IdeaError):
            a.ideas(self.call, self.profile, "Narrow the scope")
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            with self.assertRaisesRegex(a.IdeaError, "not configured"):
                a.ideas(self.call, self.profile, live=True)

    def test_structured_output_fields_anchor_and_cache(self):
        data = {"ideas": []}
        for kind in a.KINDS:
            row = {field: field for field in a.AI_FIELDS}
            row.update(
                kind=kind,
                question="Question for " + kind,
                profile_field="interests",
                profile_quote="wetlands",
                call_field="summary",
                call_quote="wetland ecology",
            )
            data["ideas"].append(row)
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "unit-test-placeholder",
                "OPENAI_MODEL": "example-model",
            },
        ):
            a.clear_cache()
            with patch.object(a, "_openai", return_value=data) as api:
                result = a.ideas(
                    self.call, self.profile | {"recipient": "private"}, live=True
                )
                self.assertEqual(result, a.ideas(self.call, self.profile, live=True))
                self.assertEqual(api.call_count, 1)
                wire = api.call_args.args[0]
                self.assertEqual(wire["model"], "example-model")
                self.assertFalse(wire["store"])
                self.assertNotIn("recipient", wire["input"])
                self.assertTrue(wire["text"]["format"]["strict"])
            a.clear_cache()
        self.assertIn("wetland ecology", result[0]["grounding"])
        data["ideas"][0]["call_quote"] = "unverified quotation"
        with self.assertRaisesRegex(a.IdeaError, "quotation"):
            a._validate(data, self.call, self.profile)
        with self.assertRaisesRegex(a.IdeaError, "three"):
            a._validate({"ideas": []}, self.call, self.profile)
        data["ideas"][0]["unexpected"] = True
        with self.assertRaisesRegex(a.IdeaError, "unexpected"):
            a._validate(data, self.call, self.profile)


if __name__ == "__main__":
    unittest.main()
