import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import load_envelope.llama_lab as llama_lab
from examples import measure_independent, measure_slots
from load_envelope.provenance import canonical_sha256


class LabProtocolTests(unittest.TestCase):
    def test_fresh_binding_covers_executed_request_and_capture_inputs(self):
        settings = measure_independent.experiment_settings(18080)
        protocol = settings["collector_protocol"]

        self.assertEqual(protocol["request_body"], llama_lab.BODY)
        for name, (prompt, n_predict) in llama_lab.PROMPTS.items():
            self.assertEqual(protocol["prompts"][name], {
                "sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                "n_predict": n_predict,
            })
            self.assertNotIn(prompt, json.dumps(protocol, sort_keys=True))
        self.assertEqual(protocol["warmup"], measure_independent.WARMUP)
        self.assertEqual(protocol["capture"], measure_independent.FRESH_CAPTURE)
        self.assertEqual(protocol["ordering"], measure_independent.FRESH_ORDERING)
        self.assertEqual(
            protocol["source"]["collector"]["sha256"],
            measure_independent.sha256_file(Path(llama_lab.__file__)),
        )
        self.assertEqual(
            protocol["source"]["runner"]["sha256"],
            measure_independent.sha256_file(Path(measure_independent.__file__)),
        )

        spec = measure_independent.plan()
        expected_design = canonical_sha256({key: value for key, value in spec["design"].items()
                                            if key != "protocol"})
        sidecar = measure_independent.bind_environment(spec, "Vulkan0", settings)
        payload = {key: value for key, value in sidecar.items()
                   if key not in ("environment_sha256", "protocol")}
        self.assertEqual(sidecar["design_sha256"], expected_design)
        self.assertEqual(sidecar["environment_sha256"], canonical_sha256(payload))
        self.assertEqual(sidecar["protocol"], "env-" + sidecar["environment_sha256"])
        self.assertEqual(spec["design"]["protocol"], sidecar["protocol"])

    def test_binding_changes_when_executed_protocol_inputs_change(self):
        def digest():
            spec = measure_independent.plan()
            sidecar = measure_independent.bind_environment(
                spec, "Vulkan0", measure_independent.experiment_settings(18080))
            return sidecar["environment_sha256"]

        baseline = digest()
        with patch.dict(llama_lab.BODY, {"temperature": 1}):
            self.assertNotEqual(digest(), baseline)
        with patch.dict(measure_independent.FRESH_CAPTURE, {"workers": 15}):
            self.assertNotEqual(digest(), baseline)
        with patch.dict(measure_independent.WARMUP, {"timeout": 14}):
            self.assertNotEqual(digest(), baseline)

    def test_slot_binding_covers_profiles_capture_and_ordering(self):
        settings = measure_slots.experiment_settings(19080)
        protocol = settings["collector_protocol"]

        self.assertEqual(settings["slot_profiles"], {
            "slot-1": {"slots": 1, "context": measure_independent.CONTEXT_PER_SLOT},
            "slot-2": {"slots": 2, "context": 2 * measure_independent.CONTEXT_PER_SLOT},
        })
        self.assertEqual(protocol["capture"], measure_slots.SLOT_CAPTURE)
        self.assertEqual(protocol["ordering"], measure_slots.SLOT_ORDERING)
        self.assertEqual(
            protocol["source"]["runner"]["sha256"],
            measure_independent.sha256_file(Path(measure_slots.__file__)),
        )
        self.assertEqual(protocol["source"]["helper"], {
            "name": "examples.measure_independent",
            "sha256": measure_independent.sha256_file(Path(measure_independent.__file__)),
        })

        spec = measure_slots.plan()
        baseline = measure_independent.bind_environment(spec, "Vulkan0", settings)
        with patch.dict(measure_slots.SLOT_ORDERING, {"arm_order_seed_base": 8175}):
            changed_spec = measure_slots.plan()
            changed = measure_independent.bind_environment(
                changed_spec, "Vulkan0", measure_slots.experiment_settings(19080))
        self.assertNotEqual(changed["environment_sha256"], baseline["environment_sha256"])

    def test_partial_grid_is_written_before_nonzero_result(self):
        with TemporaryDirectory() as temp:
            output = Path(temp)
            result = measure_independent.finalize_study(output, measure_independent.plan(), [])
            self.assertEqual(result, 2)
            study = json.loads((output / "study.json").read_text(encoding="utf-8"))
            self.assertEqual(study["runs"], [])


if __name__ == "__main__":
    unittest.main()
