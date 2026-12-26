import json
from pathlib import Path

import httpx

from rqark_app.config.manager import ConfigManager
from rqark_app.libs.io import IoHelper

CLOUD_YML = """
enabled: true
url: https://cloud.test
api_key: secret
"""

DEVICE = '9f8e7d6c-5b4a-4321-8fed-cba987654321'


def cloud_transport(requests: list[httpx.Request], devices: list[dict] | None = None, register_status: int = 201) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == '/api/devices' and request.method == 'POST':
            if register_status >= 400:
                return httpx.Response(register_status, json={'error': {'code': 'INTERNAL', 'message': 'boom'}})
            body = json.loads(request.content)
            return httpx.Response(register_status, json={'id': 'row-1', 'device_id': body['device_id'], 'name': body.get('name', '')})
        if request.url.path == '/api/devices' and request.method == 'GET':
            return httpx.Response(200, json=devices or [])
        if request.url.path in {'/api/agents', '/api/providers'}:
            return httpx.Response(200, json=[])
        return httpx.Response(404, json={'error': {'code': 'NOT_FOUND', 'message': request.url.path}})

    return httpx.MockTransport(handler)


async def test_a_cloud_without_a_device_gets_one_written_after_registration(tmp_path: Path):
    (tmp_path / 'cloud.yml').write_text(CLOUD_YML, encoding='utf-8')
    requests: list[httpx.Request] = []

    config_mgr = ConfigManager(str(tmp_path), cloud_transport=cloud_transport(requests))
    config_mgr.prepare()
    await config_mgr.load_catalog()
    try:
        posted = [r for r in requests if r.url.path == '/api/devices' and r.method == 'POST']
        assert len(posted) == 1
        body = json.loads(posted[0].content)
        assert body['device_id'] == config_mgr.cloud_info['device']
        assert posted[0].headers['X-Rqark-Device'] == body['device_id']
        assert IoHelper().read(tmp_path / 'cloud.yml')['device'] == body['device_id']
        assert IoHelper().read(tmp_path / 'cloud.yml')['api_key'] == 'secret'
    finally:
        await config_mgr.aclose()


async def test_a_stored_device_is_sent_as_a_header_and_posted_as_is(tmp_path: Path):
    (tmp_path / 'cloud.yml').write_text(CLOUD_YML + f'device: {DEVICE}\n', encoding='utf-8')
    requests: list[httpx.Request] = []

    config_mgr = ConfigManager(str(tmp_path), cloud_transport=cloud_transport(requests))
    config_mgr.prepare()
    await config_mgr.load_catalog()
    try:
        posted = [r for r in requests if r.url.path == '/api/devices' and r.method == 'POST']
        assert len(posted) == 1
        assert json.loads(posted[0].content)['device_id'] == DEVICE
        assert all(r.headers['X-Rqark-Device'] == DEVICE for r in requests)
        assert IoHelper().read(tmp_path / 'cloud.yml')['device'] == DEVICE
    finally:
        await config_mgr.aclose()


async def test_a_failed_registration_leaves_cloud_yml_untouched(tmp_path: Path):
    (tmp_path / 'cloud.yml').write_text(CLOUD_YML, encoding='utf-8')
    requests: list[httpx.Request] = []

    config_mgr = ConfigManager(str(tmp_path), cloud_transport=cloud_transport(requests, register_status=500))
    config_mgr.prepare()
    await config_mgr.load_catalog()
    try:
        assert 'device' not in IoHelper().read(tmp_path / 'cloud.yml')
        assert config_mgr.cloud_client.config.device == ''
    finally:
        await config_mgr.aclose()


async def test_a_local_cloud_does_not_register_a_device(tmp_path: Path):
    requests: list[httpx.Request] = []

    config_mgr = ConfigManager(str(tmp_path), cloud_transport=cloud_transport(requests))
    config_mgr.prepare()
    await config_mgr.load_catalog()

    assert config_mgr.cloud_client is None
    assert requests == []
