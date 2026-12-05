import unittest

from core.settings_utils import build_database_config, get_allowed_hosts


class SettingsUtilsTests(unittest.TestCase):
    def test_build_database_config_uses_database_url(self):
        config = build_database_config(
            {
                "DATABASE_URL": "postgres://dbuser:dbpass@db.example.com:5432/appdb",
                "DB_NAME": "wrong_db",
                "DB_USER": "wrong_user",
                "DB_PASSWORD": "wrong_pass",
                "DB_HOST": "localhost",
                "DB_PORT": "5432",
            }
        )

        self.assertEqual(config["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(config["NAME"], "appdb")
        self.assertEqual(config["USER"], "dbuser")
        self.assertEqual(config["PASSWORD"], "dbpass")
        self.assertEqual(config["HOST"], "db.example.com")
        self.assertEqual(config["PORT"], "5432")

    def test_get_allowed_hosts_includes_render_hostname(self):
        hosts = get_allowed_hosts(
            {
                "ALLOWED_HOSTS": "localhost,127.0.0.1",
                "RENDER_EXTERNAL_HOSTNAME": "myapp.onrender.com",
            }
        )

        self.assertIn("localhost", hosts)
        self.assertIn("myapp.onrender.com", hosts)
        self.assertNotIn("0.0.0.0", hosts)


if __name__ == "__main__":
    unittest.main()
