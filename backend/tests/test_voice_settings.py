from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from alembic import command
from fastapi.testclient import TestClient

from app.main import app
from http_helpers import owner_headers
from test_lifeos_migration import DisposableDatabase


PATH = "/api/voice/settings"
DEFAULT = {"enabled": False, "model": "nova-3", "language": "ru", "timeout_seconds": 30, "max_seconds": 90}


class VoiceSettingsTests(DisposableDatabase):
    def setUp(self):
        super().setUp()
        command.upgrade(self.config, "head")

    def test_voice_settings_owner_only(self):
        with TestClient(app) as client:
            self.assertEqual(client.get(PATH).status_code, 401)
            self.assertEqual(client.put(PATH, json=DEFAULT).status_code, 401)
            self.assertEqual(client.get(PATH, headers=owner_headers()).status_code, 200)

    def test_disabled_default_and_strict_values(self):
        with TestClient(app, headers=owner_headers()) as client:
            response = client.get(PATH)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), dict(DEFAULT, version=1))
            tag = response.headers["etag"]
            self.assertRegex(tag, '^"[^"]+"$')
            headers = {"If-Match": tag}
            invalid = [
                {"api_key": "private-marker"}, {"private-marker": 1}, {"url": "https://private-marker"},
                {"model": "private-marker"}, {"language": "xx"}, {"enabled": 1}, {"enabled": "true"},
                {"version": 1},
            ]
            for name in ("timeout_seconds", "max_seconds"):
                invalid.extend({name: value} for value in (True, 0, 91, 2.5, "30"))
            with self.assertLogs(level="INFO") as logs:
                for payload in [{}, *[DEFAULT | change for change in invalid]]:
                    with self.subTest(payload=payload):
                        rejected = client.put(PATH, json=payload, headers=headers)
                        self.assertEqual(rejected.status_code, 422)
                        self.assertNotIn("private-marker", rejected.text)
            self.assertNotIn("private-marker", "".join(logs.output))
            same = client.put(PATH, json=DEFAULT, headers=headers)
            self.assertEqual(same.headers["etag"], tag)
            with self.engine.connect() as conn:
                self.assertEqual(conn.exec_driver_sql("SELECT count(*) FROM voice_settings").scalar_one(), 0)
            changed = dict(DEFAULT, enabled=True, language="uk", model="nova-3-general", timeout_seconds=90,
                           max_seconds=1)
            saved = client.put(PATH, json=changed, headers=headers)
            self.assertEqual(saved.json(), dict(changed, version=2))
            self.assertNotEqual(saved.headers["etag"], tag)
        with TestClient(app, headers=owner_headers()) as restarted:
            read = restarted.get(PATH)
            self.assertEqual(read.json(), saved.json())
            self.assertEqual(read.headers["etag"], saved.headers["etag"])
            same = restarted.put(PATH, json=changed, headers={"If-Match": saved.headers["etag"]})
            self.assertEqual(same.headers["etag"], saved.headers["etag"])
            self.assertEqual(same.json(), saved.json())

    def test_voice_settings_concurrent_replace(self):
        with TestClient(app, headers=owner_headers()) as client:
            response = client.get(PATH)
            self.assertEqual(response.status_code, 200)
            tag = response.headers["etag"]
            self.assertEqual(client.put(PATH, json=DEFAULT).status_code, 428)
            for values in (["W/" + tag], [tag, tag], [tag + ", " + tag], ["*"]):
                rejected = client.put(PATH, json=DEFAULT, headers=[("If-Match", value) for value in values])
                self.assertEqual(rejected.status_code, 412)
            barrier = Barrier(2)

            def replace(language):
                barrier.wait(timeout=5)
                return client.put(PATH, json=dict(DEFAULT, language=language), headers={"If-Match": tag})

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(replace, ("en", "uk")))
            self.assertCountEqual([result.status_code for result in results], [200, 412])
            winner = next(result for result in results if result.status_code == 200)
            self.assertEqual(client.put(PATH, json=DEFAULT, headers={"If-Match": tag}).status_code, 412)
            self.assertEqual(client.get(PATH).json(), winner.json())
