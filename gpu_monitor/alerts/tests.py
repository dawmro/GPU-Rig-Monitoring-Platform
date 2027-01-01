from types import SimpleNamespace

from django.test import SimpleTestCase

from alerts import checks, rules


class RuleCatalogTests(SimpleTestCase):
    def test_catalog_check_reports_no_errors(self):
        self.assertEqual(checks.check_rule_catalog(None), [])

    def test_sources_do_not_reference_timeseries_models(self):
        self.assertEqual(checks.check_no_timeseries_source(None), [])

    def test_expected_rule_keys(self):
        self.assertEqual(
            list(rules.RULES),
            ['rig_offline', 'rig_recovered', 'gpu_temp', 'cpu_temp',
             'storage_usage', 'memory_usage'],
        )

    def test_status_rules_are_default_on_metric_rules_default_off(self):
        for key, spec in rules.RULES.items():
            if spec.is_status:
                self.assertTrue(spec.default_enabled, key)
            else:
                self.assertFalse(spec.default_enabled, key)

    def test_every_metric_rule_has_extractor_and_threshold(self):
        for key, spec in rules.RULES.items():
            if spec.is_status:
                self.assertIsNone(spec.extract, key)
                self.assertIsNone(spec.threshold, key)
            else:
                self.assertTrue(callable(spec.extract), key)
                self.assertIsNotNone(spec.threshold, key)

    def test_threshold_defaults_inside_bounds(self):
        for key, spec in rules.RULES.items():
            if spec.threshold is None:
                continue
            t = spec.threshold
            self.assertLess(t.min, t.default, key)
            self.assertLessEqual(t.default, t.max, key)
            self.assertGreaterEqual(t.clear_margin, 0, key)
            self.assertLess(t.clear_margin, t.default, key)

    def test_groups_exist(self):
        group_keys = {key for key, _label in rules.GROUPS}
        for key, spec in rules.RULES.items():
            self.assertIn(spec.group, group_keys, key)


class RuleResolutionTests(SimpleTestCase):
    def test_enabled_defaults_without_row(self):
        spec = rules.RULES['gpu_temp']
        self.assertFalse(rules.effective_enabled(spec, None))
        self.assertTrue(rules.effective_enabled(rules.RULES['rig_offline'], None))

    def test_row_overrides_default(self):
        spec = rules.RULES['rig_offline']
        row = SimpleNamespace(is_enabled=False, threshold=None)
        self.assertFalse(rules.effective_enabled(spec, row))

    def test_threshold_uses_row_then_default(self):
        spec = rules.RULES['gpu_temp']
        self.assertEqual(rules.effective_threshold(spec, None), spec.threshold.default)
        row = SimpleNamespace(is_enabled=True, threshold=None)
        self.assertEqual(rules.effective_threshold(spec, row), spec.threshold.default)
        row = SimpleNamespace(is_enabled=True, threshold=91.5)
        self.assertEqual(rules.effective_threshold(spec, row), 91.5)


class ExtractorTests(SimpleTestCase):
    def _snapshot(self, **kwargs):
        defaults = dict(
            gpu_temps_json=[],
            cpu_temp_c=None,
            storage_devices_json=[],
            storage_usage_pcts_json=[],
            mem_used_bytes=None,
            mem_total_bytes=None,
        )
        defaults.update(kwargs)
        return SimpleNamespace(**defaults)

    def test_gpu_temps_use_index_subjects_and_skip_none(self):
        snap = self._snapshot(gpu_temps_json=[72.0, None, 80.5])
        self.assertEqual(rules.RULES['gpu_temp'].extract(snap),
                         [('gpu:0', 72.0), ('gpu:2', 80.5)])

    def test_cpu_temp_missing_is_empty(self):
        self.assertEqual(rules.RULES['cpu_temp'].extract(self._snapshot()), [])
        self.assertEqual(rules.RULES['cpu_temp'].extract(self._snapshot(cpu_temp_c=61.0)),
                         [('', 61.0)])

    def test_storage_pairs_devices_with_percentages(self):
        snap = self._snapshot(
            storage_devices_json=['/dev/sda', '/dev/nvme0n1'],
            storage_usage_pcts_json=[93.0, None],
        )
        self.assertEqual(rules.RULES['storage_usage'].extract(snap),
                         [('disk:/dev/sda', 93.0)])

    def test_memory_percentage_derived_and_skips_unknown_total(self):
        snap = self._snapshot(mem_used_bytes=7, mem_total_bytes=10)
        self.assertEqual(rules.RULES['memory_usage'].extract(snap), [('', 70.0)])
        snap = self._snapshot(mem_used_bytes=7, mem_total_bytes=0)
        self.assertEqual(rules.RULES['memory_usage'].extract(snap), [])
        snap = self._snapshot()
        self.assertEqual(rules.RULES['memory_usage'].extract(snap), [])


class SubjectTests(SimpleTestCase):
    def test_split_subject(self):
        self.assertEqual(rules.split_subject(''), (None, ''))
        self.assertEqual(rules.split_subject('gpu:0'), ('gpu', '0'))
        self.assertEqual(rules.split_subject('disk:/dev/sda'), ('disk', '/dev/sda'))