import unittest
from unittest.mock import patch

from euiccbridge.core.device_topology import discover_devices


class DeviceTopologyTests(unittest.TestCase):
    @patch("euiccbridge.core.device_topology.discover_cellular_interfaces", return_value=["wwp0s3u2i4", "wwp0s3u3i4"])
    @patch("euiccbridge.core.device_topology.discover_qmi_devices", return_value=["/dev/cdc-wdm0", "/dev/cdc-wdm1"])
    @patch(
        "euiccbridge.core.device_topology.discover_at_ports",
        return_value=["/dev/ttyUSB1", "/dev/ttyUSB2", "/dev/ttyUSB3", "/dev/ttyUSB4", "/dev/ttyUSB5", "/dev/ttyUSB6", "/dev/ttyUSB7", "/dev/ttyUSB8"],
    )
    @patch("euiccbridge.core.device_topology._resolve_device_symlink")
    def test_groups_two_devices_by_usb_topology(self, mock_resolve, _ports, _qmi, _ifaces):
        # mirrors the real sysfs layout captured on the two-EC25 VM: device
        # "5-3" owns ttyUSB1-4/cdc-wdm0/wwp0s3u3i4, "5-2" owns ttyUSB5-8/cdc-wdm1/wwp0s3u2i4
        mapping = {
            "ttyUSB1": "/sys/devices/.../usb5/5-3/5-3:1.0/ttyUSB1",
            "ttyUSB2": "/sys/devices/.../usb5/5-3/5-3:1.1/ttyUSB2",
            "ttyUSB3": "/sys/devices/.../usb5/5-3/5-3:1.2/ttyUSB3",
            "ttyUSB4": "/sys/devices/.../usb5/5-3/5-3:1.3/ttyUSB4",
            "ttyUSB5": "/sys/devices/.../usb5/5-2/5-2:1.0/ttyUSB5",
            "ttyUSB6": "/sys/devices/.../usb5/5-2/5-2:1.1/ttyUSB6",
            "ttyUSB7": "/sys/devices/.../usb5/5-2/5-2:1.2/ttyUSB7",
            "ttyUSB8": "/sys/devices/.../usb5/5-2/5-2:1.3/ttyUSB8",
            "cdc-wdm0": "/sys/devices/.../usb5/5-3/5-3:1.4",
            "cdc-wdm1": "/sys/devices/.../usb5/5-2/5-2:1.4",
            "wwp0s3u3i4": "/sys/devices/.../usb5/5-3/5-3:1.4",
            "wwp0s3u2i4": "/sys/devices/.../usb5/5-2/5-2:1.4",
        }
        mock_resolve.side_effect = lambda class_dir, name: mapping[name]

        with patch("euiccbridge.core.device_topology._usb_identity") as mock_identity:
            mock_identity.side_effect = lambda root: {"usb_path": root.rsplit("/", 1)[-1], "serial": None}
            devices = discover_devices()

        self.assertEqual(len(devices), 2)
        by_path = {d["usb_path"]: d for d in devices}
        self.assertEqual(by_path["5-3"]["at_ports"], ["/dev/ttyUSB1", "/dev/ttyUSB2", "/dev/ttyUSB3", "/dev/ttyUSB4"])
        self.assertEqual(by_path["5-3"]["qmi_devices"], ["/dev/cdc-wdm0"])
        self.assertEqual(by_path["5-3"]["interfaces"], ["wwp0s3u3i4"])
        self.assertEqual(by_path["5-2"]["at_ports"], ["/dev/ttyUSB5", "/dev/ttyUSB6", "/dev/ttyUSB7", "/dev/ttyUSB8"])
        self.assertEqual(by_path["5-2"]["label"], "5-2")  # falls back to usb_path when no serial

    @patch("euiccbridge.core.device_topology.discover_cellular_interfaces", return_value=[])
    @patch("euiccbridge.core.device_topology.discover_qmi_devices", return_value=["/dev/cdc-wdm0"])
    @patch("euiccbridge.core.device_topology.discover_at_ports", return_value=["/dev/ttyUSB2"])
    @patch("euiccbridge.core.device_topology._resolve_device_symlink", return_value=None)
    def test_unresolvable_symlinks_are_skipped_not_crashed(self, _resolve, _ports, _qmi, _ifaces):
        # e.g. running on a non-Linux host, or a device with no sysfs entry
        self.assertEqual(discover_devices(), [])

    def test_usb_device_root_matches_device_not_interface(self):
        from euiccbridge.core.device_topology import _usb_device_root

        self.assertEqual(_usb_device_root("/sys/devices/pci0000:00/usb5/5-3/5-3:1.2/ttyUSB3"), "/sys/devices/pci0000:00/usb5/5-3")
        self.assertIsNone(_usb_device_root(None))
        self.assertIsNone(_usb_device_root("/sys/devices/pci0000:00/usb5"))


if __name__ == "__main__":
    unittest.main()
