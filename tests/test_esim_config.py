import unittest

from euiccbridge.core.config import Config
from euiccbridge.core.esim import _lpac_args


class EsimConfigTests(unittest.TestCase):
    def test_default_lpac_args(self):
        self.assertEqual(
            list(_lpac_args(Config(), "enable", iccid="891234")),
            ["profile", "enable", "891234"],
        )

    def test_lpac_args_can_be_overridden(self):
        config = Config(lpac_commands={"enable": ["profile", "set-nickname", "{iccid}", "x"]})
        self.assertEqual(
            list(_lpac_args(config, "enable", iccid="891234")),
            ["profile", "set-nickname", "891234", "x"],
        )


if __name__ == "__main__":
    unittest.main()
