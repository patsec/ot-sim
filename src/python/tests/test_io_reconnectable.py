"""The io module's optional <reconnectable> element.

Run from src/python with: python3 -m unittest discover -s tests

The HELICS calls are replaced, so no broker is needed.
"""

import unittest
import xml.etree.ElementTree as ET

from unittest import mock

import helics as h

from otsim.helics_helper import HelicsFederate
from otsim.io import io as io_module


CONFIG = '''
<io name="helics-federate">
  <broker-endpoint>127.0.0.1</broker-endpoint>
  <federate-name>test-io</federate-name>
  {extra}
  <subscription>
    <key>Source/bus.voltage</key>
    <type>double</type>
    <tag>bus.voltage</tag>
  </subscription>
  <publication>
    <key>bus.closed</key>
    <type>boolean</type>
    <tag>bus.closed</tag>
  </publication>
  <endpoint name="Source/updates">
    <tag key="bus.closed">bus.closed</tag>
  </endpoint>
</io>
'''

# every function of the HELICS API, so the tests never reach a broker
HELICS_CALLS = [
  name for name in dir(h)
  if name.startswith('helics') and callable(getattr(h, name))
]


class ReconnectableTest(unittest.TestCase):
  def setUp(self):
    # every HELICS call made while the federate is set up, in order
    self.calls = mock.Mock()

    for name in HELICS_CALLS:
      patcher = mock.patch.object(h, name, getattr(self.calls, name))
      patcher.start()
      self.addCleanup(patcher.stop)

    for name in ['Subscriber', 'Pusher', 'MetricsPusher']:
      patcher = mock.patch.object(io_module, name)
      patcher.start()
      self.addCleanup(patcher.stop)

    # The io module collects its settings on the HelicsFederate class.
    saved = {
      k: v for k, v in vars(HelicsFederate).items()
      if not k.startswith('_') and not callable(v)
    }

    HelicsFederate.publications  = []
    HelicsFederate.subscriptions = []
    HelicsFederate.endpoints     = []

    def restore():
      for k, v in saved.items():
        setattr(HelicsFederate, k, v)

    self.addCleanup(restore)

  def build(self, extra=''):
    el = ET.fromstring(CONFIG.format(extra=extra))

    with mock.patch('builtins.print'):
      io_module.IO('tcp://127.0.0.1:5678', 'tcp://127.0.0.1:1234', el)

    return [c[0] for c in self.calls.mock_calls]

  def flag_calls(self):
    return [
      c for c in self.calls.helicsFederateInfoSetFlagOption.call_args_list
      if c.args[1] == h.helics_handle_option_reconnectable
    ]

  def test_absent_sets_nothing(self):
    self.build()

    self.assertEqual(self.flag_calls(), [])

  def test_false_sets_nothing(self):
    self.build('<reconnectable>false</reconnectable>')

    self.assertEqual(self.flag_calls(), [])

  def test_true_sets_flag_on_federate_info(self):
    for text in ['true', 'True', 'yes', '1']:
      with self.subTest(text=text):
        self.calls.reset_mock()
        HelicsFederate.publications  = []
        HelicsFederate.subscriptions = []
        HelicsFederate.endpoints     = []

        self.build(f'<reconnectable>{text}</reconnectable>')

        calls = self.flag_calls()

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].args[0], self.calls.helicsCreateFederateInfo.return_value)
        self.assertIs(calls[0].args[2], True)

  def test_flag_is_set_before_any_interface_is_registered(self):
    # The broker reads the flag when a subscription names its target, so it has
    # to be on the federate before the interfaces are registered.
    names = self.build('<reconnectable>true</reconnectable>')

    flag = max(
      i for i, c in enumerate(self.calls.mock_calls)
      if c[0] == 'helicsFederateInfoSetFlagOption'
      and c.args[1] == h.helics_handle_option_reconnectable
    )

    create = names.index('helicsCreateCombinationFederate')

    self.assertLess(flag, create)

    for name in ['helicsFederateRegisterSubscription', 'helicsFederateRegisterPublication', 'helicsFederateRegisterEndpoint']:
      self.assertLess(create, names.index(name))


if __name__ == '__main__':
  unittest.main()
