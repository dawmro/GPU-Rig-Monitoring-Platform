import json
import uuid
from django.test import TestCase, Client
from django.contrib.auth import get_user_model
from accounts.models import ApiKey
from rigs.models import Rig
from metrics_app.models import MetricSnapshot, LatestSnapshot
from metrics_app.models import GPUMetric
from metrics_app.serializers import process_ingest

User = get_user_model()


class IngestAPITestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='test@example.com', password='testpass123', username='testuser'
        )
        self.api_key = ApiKey.objects.create(
            user=self.user,
            name='test-key',
            key_hash=ApiKey.hash_key('test-api-key-123'),
        )
        self.rig_uuid = str(uuid.uuid4())
        self.client = Client()

    def _make_payload(self, rig_uuid=None, **overrides):
        payload = {
            'rig_uuid': rig_uuid or self.rig_uuid,
            'schema_version': '1.0',
            'agent_version': '1.0.0',
            'timestamp': '2024-05-20T14:32:00Z',
            'inventory': {'cpu': {'model': 'Test CPU'}},
            'metrics': {
                'cpu': {'utilization_pct': 45.2, 'temp_c': 65.0},
                'memory': {'total_bytes': 16000000000, 'used_bytes': 8000000000},
                'gpus': [{'model': 'RTX 4090', 'gpu_util_pct': 80, 'temp_c': 70}],
            },
            'software': {'hostname': 'test-rig', 'kernel': '5.15.0'},
            'errors': [],
        }
        payload.update(overrides)
        return payload

    def test_ingest_creates_rig_and_snapshot(self):
        """First ingest should create rig and return 200."""
        payload = self._make_payload()
        response = self.client.post(
            '/api/v1/ingest/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_X_API_KEY='test-api-key-123',
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['status'], 'new')

        # Rig should be created
        rig = Rig.objects.get(uuid=self.rig_uuid)
        self.assertEqual(rig.owner, self.user)
        self.assertEqual(rig.status, 'Online')

        # Snapshot should exist
        snapshot = LatestSnapshot.objects.get(rig_uuid=self.rig_uuid)
        self.assertEqual(snapshot.cpu_utilization_pct, 45.2)

    def test_ingest_idempotent(self):
        """Duplicate ingest should return 202."""
        payload = self._make_payload()
        # First request
        self.client.post(
            '/api/v1/ingest/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_X_API_KEY='test-api-key-123',
        )
        # Duplicate
        response = self.client.post(
            '/api/v1/ingest/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_X_API_KEY='test-api-key-123',
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()['status'], 'duplicate')

    def test_ingest_invalid_api_key(self):
        """Invalid API key should return 401."""
        payload = self._make_payload()
        response = self.client.post(
            '/api/v1/ingest/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_X_API_KEY='wrong-key',
        )
        self.assertEqual(response.status_code, 401)

    def test_ingest_missing_rig_uuid(self):
        """Missing rig_uuid should return 400."""
        payload = self._make_payload()
        del payload['rig_uuid']
        response = self.client.post(
            '/api/v1/ingest/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_X_API_KEY='test-api-key-123',
        )
        self.assertEqual(response.status_code, 400)

    def test_ingest_uuid_claimed_by_other_user(self):
        """UUID claimed by another user should return 409."""
        other_user = User.objects.create_user(
            email='other@example.com', password='testpass123', username='otheruser'
        )
        Rig.objects.create(uuid=self.rig_uuid, owner=other_user)

        payload = self._make_payload()
        response = self.client.post(
            '/api/v1/ingest/',
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_X_API_KEY='test-api-key-123',
        )
        self.assertEqual(response.status_code, 409)

    def test_health_endpoint(self):
        """Health endpoint should return 200."""
        response = self.client.get('/api/v1/health/')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['status'], 'healthy')


class RigModelTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='test@example.com', password='testpass123', username='testuser'
        )

    def test_rig_creation(self):
        rig = Rig.objects.create(
            name='Test Rig',
            owner=self.user,
            expected_gpus=4,
        )
        self.assertEqual(rig.status, 'Offline')
        self.assertIsNone(rig.last_seen)

    def test_rig_str(self):
        rig = Rig.objects.create(name='My Rig', owner=self.user)
        self.assertIn('My Rig', str(rig))


class ApiKeyTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='test@example.com', password='testpass123', username='testuser'
        )

    def test_key_hashing(self):
        plaintext = 'my-secret-key'
        key_hash = ApiKey.hash_key(plaintext)
        self.assertNotEqual(key_hash, plaintext)
        self.assertTrue(key_hash.startswith('$argon2'))

    def test_key_validation(self):
        plaintext = 'test-key-456'
        key = ApiKey.objects.create(
            user=self.user,
            name='test',
            key_hash=ApiKey.hash_key(plaintext),
        )
        key_obj, error = ApiKey.validate_key(plaintext)
        self.assertIsNotNone(key_obj)
        self.assertIsNone(error)

    def test_invalid_key_validation(self):
        key_obj, error = ApiKey.validate_key('nonexistent-key')
        self.assertIsNone(key_obj)


class DiskHardwareIdentifierTestCase(TestCase):
    """Disk hardware identifiers (model/vendor/serial/wwn) flow from
    the agent payload into LatestSnapshot via process_ingest.
    (W001-style regression test for the disk-identifier pipeline.)"""

    def setUp(self):
        self.user = User.objects.create_user(
            email='diskhw@example.com', password='testpass123',
            username='diskhwuser'
        )
        self.rig = Rig.objects.create(uuid=uuid.uuid4(), owner=self.user)

    def _payload(self, storage):
        return {
            'rig_uuid': str(self.rig.uuid),
            'schema_version': '1.15',
            'agent_version': '1.10.0',
            'timestamp': '2024-05-20T14:32:00Z',
            'metrics': {
                'cpu': {'utilization_pct': 1.0},
                'memory': {'total_bytes': 1000, 'used_bytes': 500},
                'storage': storage,
            },
            'software': {'hostname': 'x'},
            'errors': [],
        }

    def test_ingest_writes_disk_hardware_identifiers(self):
        storage = [
            {'device': '/dev/sda', 'mountpoint': '/', 'fstype': 'ext4',
             'capacity_bytes': 1000, 'usage_pct': 10.0,
             'model': 'Samsung SSD 870 EVO 1TB', 'vendor': 'Samsung',
             'serial': 'S6EWNF0R1234', 'wwn': '0x5002538e12345678'},
            {'device': '/dev/sdb', 'mountpoint': '/home', 'fstype': 'ext4',
             'capacity_bytes': 2000, 'usage_pct': 50.0,
             'model': None, 'vendor': None, 'serial': None, 'wwn': None},
        ]
        result, code = process_ingest(str(self.rig.uuid), self._payload(storage),
                                     self.user.id, rig=self.rig)
        self.assertIn(code, (200, 202))
        ls = LatestSnapshot.objects.get(rig_uuid=self.rig.uuid)
        self.assertEqual(ls.storage_models_json, ['Samsung SSD 870 EVO 1TB', ''])
        self.assertEqual(ls.storage_vendors_json, ['Samsung', ''])
        self.assertEqual(ls.storage_serials_json, ['S6EWNF0R1234', ''])
        self.assertEqual(ls.storage_wwns_json, ['0x5002538e12345678', ''])

    def test_ingest_without_hardware_identifiers_uses_defaults(self):
        """Older agents (schema 1.14) send no model/vendor/serial/wwn —
        server must default to empty strings, not crash."""
        storage = [
            {'device': '/dev/sda', 'mountpoint': '/', 'fstype': 'ext4',
             'capacity_bytes': 1000, 'usage_pct': 10.0},
        ]
        payload = self._payload(storage)
        payload['schema_version'] = '1.14'
        result, code = process_ingest(str(self.rig.uuid), payload,
                                     self.user.id, rig=self.rig)
        self.assertIn(code, (200, 202))
        ls = LatestSnapshot.objects.get(rig_uuid=self.rig.uuid)
        self.assertEqual(ls.storage_models_json, [''])
        self.assertEqual(ls.storage_vendors_json, [''])
        self.assertEqual(ls.storage_serials_json, [''])
        self.assertEqual(ls.storage_wwns_json, [''])

    def test_build_storage_metrics_exposes_identifiers(self):
        from dashboard.views import _build_storage_metrics
        storage = [
            {'device': '/dev/sda', 'mountpoint': '/', 'fstype': 'ext4',
             'capacity_bytes': 1000, 'usage_pct': 10.0,
             'model': 'WD Blue SN550 1TB', 'vendor': 'Western Digital',
             'serial': 'S7K5NZABF999', 'wwn': ''},
        ]
        result, code = process_ingest(str(self.rig.uuid), self._payload(storage),
                                     self.user.id, rig=self.rig)
        self.assertIn(code, (200, 202))
        ls = LatestSnapshot.objects.get(rig_uuid=self.rig.uuid)
        metrics = _build_storage_metrics(ls)
        self.assertEqual(len(metrics), 1)
        self.assertEqual(metrics[0]['model'], 'WD Blue SN550 1TB')
        self.assertEqual(metrics[0]['vendor'], 'Western Digital')
        self.assertEqual(metrics[0]['serial'], 'S7K5NZABF999')
        self.assertEqual(metrics[0]['wwn'], '')


class GPUSubvendorTestCase(TestCase):
    """AIB subvendor + board part number flow from the agent payload
    (schema 1.17) into GPUMetric + LatestSnapshot via process_ingest,
    and surface in the Live Metrics GPU card builder.
    (W001-style regression test for the GPU static identifier pipeline.)"""

    def setUp(self):
        self.user = User.objects.create_user(
            email='gpudesc@example.com', password='testpass123',
            username='gpudescuser'
        )
        self.rig = Rig.objects.create(uuid=uuid.uuid4(), owner=self.user)

    def _payload(self, gpus, schema_version='1.17', agent_version='1.12.0'):
        return {
            'rig_uuid': str(self.rig.uuid),
            'schema_version': schema_version,
            'agent_version': agent_version,
            'timestamp': '2024-05-20T14:32:00Z',
            'metrics': {
                'cpu': {'utilization_pct': 1.0},
                'memory': {'total_bytes': 1000, 'used_bytes': 500},
                'gpus': gpus,
            },
            'software': {'hostname': 'x'},
            'errors': [],
        }

    def test_ingest_writes_gpu_subvendor_and_board_part(self):
        """Schema 1.17 payload: subvendor 'MSI', board part null — the
        exact shape the Windows agent sends for the MSI RTX 3060."""
        gpus = [{
            'uuid': 'GPU-a322cff7-19cf-f056-4a38-b676c04a38aa',
            'model': 'NVIDIA GeForce RTX 3060',
            'gpu_subvendor': 'MSI',
            'gpu_board_part_number': None,
            'mem_total_mb': 12288, 'mem_used_mb': 9393, 'mem_free_mb': 2894,
            'gpu_util_pct': 39, 'temp_c': 46,
        }]
        result, code = process_ingest(str(self.rig.uuid), self._payload(gpus),
                                     self.user.id, rig=self.rig)
        self.assertIn(code, (200, 202))
        ls = LatestSnapshot.objects.get(rig_uuid=self.rig.uuid)
        self.assertEqual(ls.gpu_subvendors_json, ['MSI'])
        self.assertEqual(ls.gpu_board_part_numbers_json, [''])
        gm = GPUMetric.objects.get(rig_uuid=self.rig.uuid, gpu_index=0)
        self.assertEqual(gm.gpu_subvendor, 'MSI')
        # null board part -> stored as NULL (null=True column)
        self.assertIsNone(gm.gpu_board_part_number)

    def test_ingest_without_subvendor_uses_default(self):
        """Older agents (schema 1.16) send no gpu_subvendor key —
        server must default to empty string, not crash."""
        gpus = [{
            'uuid': 'GPU-aaaaaaaa-0000-0000-0000-000000000000',
            'model': 'NVIDIA GeForce RTX 3060',
            'mem_total_mb': 12288, 'mem_used_mb': 100, 'mem_free_mb': 12188,
        }]
        result, code = process_ingest(
            str(self.rig.uuid),
            self._payload(gpus, schema_version='1.16', agent_version='1.10.0'),
            self.user.id, rig=self.rig)
        self.assertIn(code, (200, 202))
        ls = LatestSnapshot.objects.get(rig_uuid=self.rig.uuid)
        self.assertEqual(ls.gpu_subvendors_json, [''])
        self.assertEqual(ls.gpu_board_part_numbers_json, [''])
        gm = GPUMetric.objects.get(rig_uuid=self.rig.uuid, gpu_index=0)
        self.assertEqual(gm.gpu_subvendor, '')

    def test_build_gpu_metrics_exposes_subvendor(self):
        from dashboard.views import _build_gpu_metrics
        gpus = [{
            'uuid': 'GPU-bbbbbbbb-0000-0000-0000-000000000000',
            'model': 'NVIDIA GeForce RTX 3060',
            'gpu_subvendor': 'MSI',
            'gpu_board_part_number': 'MSI Ventus',
            'mem_total_mb': 12288, 'mem_used_mb': 100, 'mem_free_mb': 12188,
        }]
        result, code = process_ingest(str(self.rig.uuid), self._payload(gpus),
                                     self.user.id, rig=self.rig)
        self.assertIn(code, (200, 202))
        ls = LatestSnapshot.objects.get(rig_uuid=self.rig.uuid)
        metrics = _build_gpu_metrics(ls)
        self.assertEqual(len(metrics), 1)
        self.assertEqual(metrics[0]['gpu_subvendor'], 'MSI')
        self.assertEqual(metrics[0]['gpu_board_part_number'], 'MSI Ventus')




class GPUPhase2StaticIdentifiersTestCase(TestCase):
    """GPU Phase 2 static identifiers (VBIOS, PCIe bus ID, Architecture, etc.)
    flow from the agent payload (schema 1.18+) into GPUMetric + LatestSnapshot
    via process_ingest, and surface in the Live Metrics GPU card builder.
    (W001-style regression test for the GPU Phase 2 static identifier pipeline.)"""

    def setUp(self):
        self.user = User.objects.create_user(
            email='phase2@example.com', password='testpass123',
            username='phase2user'
        )
        self.rig = Rig.objects.create(uuid=uuid.uuid4(), owner=self.user)

    def _payload(self, gpus, schema_version='1.18', agent_version='1.13.0'):
        return {
            'rig_uuid': str(self.rig.uuid),
            'schema_version': schema_version,
            'agent_version': agent_version,
            'timestamp': '2026-10-01T02:35:00Z',
            'metrics': {
                'cpu': {'utilization_pct': 1.0},
                'memory': {'total_bytes': 1000, 'used_bytes': 500},
                'gpus': gpus,
            },
            'software': {'hostname': 'x'},
            'errors': [],
        }

    def test_ingest_writes_phase2_static_identifiers(self):
        """Schema 1.18 payload with all Phase 2 fields."""
        gpus = [{
            'uuid': 'GPU-phase2-test-001',
            'model': 'NVIDIA GeForce RTX 4090',
            'gpu_subvendor': 'ASUS',
            'gpu_board_part_number': 'ROG Strix',
            # Phase 2 fields
            'gpu_vbios': '95.02.xx',
            'pci_bus_id': '0000:01:00.0',
            'gpu_architecture': 'Ada',
            'gpu_bus_type': 'PCIe',
            'gpu_board_id': 1234,
            'gpu_serial': 'SN123456789',
            'gpu_pci_subsystem': '1043:2951',
            'gpu_inforom': {'OEM': '1.0', 'VBIOS': '95.02.xx', 'EFI': '2.1'},
            'mem_total_mb': 24576, 'mem_used_mb': 100, 'mem_free_mb': 24476,
        }]
        result, code = process_ingest(str(self.rig.uuid), self._payload(gpus),
                                     self.user.id, rig=self.rig)
        self.assertIn(code, (200, 202))
        ls = LatestSnapshot.objects.get(rig_uuid=self.rig.uuid)
        # Check all Phase 2 arrays in LatestSnapshot
        self.assertEqual(ls.gpu_vbios_json, ['95.02.xx'])
        self.assertEqual(ls.gpu_pci_bus_ids_json, ['0000:01:00.0'])
        self.assertEqual(ls.gpu_architecture_json, ['Ada'])
        self.assertEqual(ls.gpu_bus_type_json, ['PCIe'])
        self.assertEqual(ls.gpu_board_ids_json, [1234])
        self.assertEqual(ls.gpu_serials_json, ['SN123456789'])
        self.assertEqual(ls.gpu_pci_subsystems_json, ['1043:2951'])
        self.assertEqual(ls.gpu_inforom_json, [{'OEM': '1.0', 'VBIOS': '95.02.xx', 'EFI': '2.1'}])
        # Check GPUMetric per-row fields
        gm = GPUMetric.objects.get(rig_uuid=self.rig.uuid, gpu_index=0)
        self.assertEqual(gm.gpu_vbios, '95.02.xx')
        self.assertEqual(gm.pci_bus_id, '0000:01:00.0')
        self.assertEqual(gm.gpu_architecture, 'Ada')
        self.assertEqual(gm.gpu_bus_type, 'PCIe')
        self.assertEqual(gm.gpu_board_id, 1234)
        self.assertEqual(gm.gpu_serial, 'SN123456789')
        self.assertEqual(gm.gpu_pci_subsystem, '1043:2951')
        self.assertEqual(gm.gpu_inforom, {'OEM': '1.0', 'VBIOS': '95.02.xx', 'EFI': '2.1'})

    def test_ingest_phase2_missing_fields_uses_defaults(self):
        """Older agents (schema 1.17) without Phase 2 keys — server must
        default to empty string/0/{}, not crash."""
        gpus = [{
            'uuid': 'GPU-phase2-missing-001',
            'model': 'NVIDIA GeForce RTX 4090',
            'gpu_subvendor': 'ASUS',
            'gpu_board_part_number': 'ROG Strix',
            # No Phase 2 keys
            'mem_total_mb': 24576, 'mem_used_mb': 100, 'mem_free_mb': 24476,
        }]
        result, code = process_ingest(
            str(self.rig.uuid),
            self._payload(gpus, schema_version='1.17', agent_version='1.12.0'),
            self.user.id, rig=self.rig)
        self.assertIn(code, (200, 202))
        ls = LatestSnapshot.objects.get(rig_uuid=self.rig.uuid)
        self.assertEqual(ls.gpu_vbios_json, [''])
        self.assertEqual(ls.gpu_pci_bus_ids_json, [''])
        self.assertEqual(ls.gpu_architecture_json, [''])
        self.assertEqual(ls.gpu_bus_type_json, [''])
        self.assertEqual(ls.gpu_board_ids_json, [0])
        self.assertEqual(ls.gpu_serials_json, [''])
        self.assertEqual(ls.gpu_pci_subsystems_json, [''])
        self.assertEqual(ls.gpu_inforom_json, [{}])
        gm = GPUMetric.objects.get(rig_uuid=self.rig.uuid, gpu_index=0)
        self.assertEqual(gm.gpu_vbios, '')
        self.assertEqual(gm.pci_bus_id, '')
        self.assertEqual(gm.gpu_architecture, '')
        self.assertEqual(gm.gpu_bus_type, '')
        self.assertEqual(gm.gpu_board_id, 0)
        self.assertEqual(gm.gpu_serial, '')
        self.assertEqual(gm.gpu_pci_subsystem, '')
        self.assertIsNone(gm.gpu_inforom)

    def test_build_gpu_metrics_exposes_phase2_fields(self):
        from dashboard.views import _build_gpu_metrics
        gpus = [{
            'uuid': 'GPU-phase2-view-001',
            'model': 'NVIDIA GeForce RTX 4090',
            'gpu_subvendor': 'ASUS',
            'gpu_board_part_number': 'ROG Strix',
            'gpu_vbios': '95.02.xx',
            'pci_bus_id': '0000:01:00.0',
            'gpu_architecture': 'Ada',
            'gpu_bus_type': 'PCIe',
            'gpu_board_id': 1234,
            'gpu_serial': 'SN123456789',
            'gpu_pci_subsystem': '1043:2951',
            'gpu_inforom': {'OEM': '1.0', 'VBIOS': '95.02.xx'},
            'mem_total_mb': 24576, 'mem_used_mb': 100, 'mem_free_mb': 24476,
        }]
        result, code = process_ingest(str(self.rig.uuid), self._payload(gpus),
                                     self.user.id, rig=self.rig)
        self.assertIn(code, (200, 202))
        ls = LatestSnapshot.objects.get(rig_uuid=self.rig.uuid)
        metrics = _build_gpu_metrics(ls)
        self.assertEqual(len(metrics), 1)
        m = metrics[0]
        self.assertEqual(m['gpu_vbios'], '95.02.xx')
        self.assertEqual(m['pci_bus_id'], '0000:01:00.0')
        self.assertEqual(m['gpu_architecture'], 'Ada')
        self.assertEqual(m['gpu_bus_type'], 'PCIe')
        self.assertEqual(m['gpu_board_id'], 1234)
        self.assertEqual(m['gpu_serial'], 'SN123456789')
        self.assertEqual(m['gpu_pci_subsystem'], '1043:2951')
        self.assertEqual(m['gpu_inforom'], {'OEM': '1.0', 'VBIOS': '95.02.xx'})


class CleanupOldDataErrorTests(TestCase):
    """A failing COUNT must be caught per table, not abort the run."""

    def test_count_error_is_caught_per_table(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from io import StringIO
        from django.utils import timezone
        from metrics_app.management.commands import cleanup_old_data

        class BrokenConnection:
            def cursor(self):
                raise RuntimeError('db down')

        command = cleanup_old_data.Command()
        command.stdout = StringIO()
        command.style = SimpleNamespace(
            ERROR=lambda s: s, SUCCESS=lambda s: s,
            WARNING=lambda s: s, MIGRATE_HEADING=lambda s: s,
        )
        with patch.object(cleanup_old_data, 'connection', BrokenConnection()):
            deleted = command._cleanup_table(
                {'table': 'metrics_gpumetric', 'pk': 'id', 'has_ts': True},
                timezone.now(), dry_run=False, verbose=False,
            )

        self.assertEqual(deleted, 0)
        self.assertIn('FAILED', command.stdout.getvalue())
