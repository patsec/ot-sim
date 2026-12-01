"""The io module's optional <reentrant> element, and how a reentrant module
exits to be restarted when its HELICS thread fails.

Run from src/python with: python3 -m unittest discover -s tests

The HELICS calls are replaced, so no broker is needed.
"""

import os, subprocess, sys, tempfile, textwrap, threading, unittest
import xml.etree.ElementTree as ET

from unittest import mock

import helics as h

from otsim.helics_helper import HelicsFederate
from otsim.io import io as io_module


CONFIG = '''
<io name="{name}">
  <broker-endpoint>127.0.0.1</broker-endpoint>
  <federate-name>{name}</federate-name>
  {extra}
  <subscription>
    <key>Source/bus.voltage</key>
    <type>double</type>
    <tag>bus.voltage</tag>
  </subscription>
</io>
'''

# every function of the HELICS API, so the tests never reach a broker
HELICS_CALLS = [
  name for name in dir(h)
  if name.startswith('helics') and callable(getattr(h, name))
]


class Base(unittest.TestCase):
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


class ReentrantTest(Base):
  def build(self, extra=''):
    el = ET.fromstring(CONFIG.format(name='test-io', extra=extra))

    with mock.patch('builtins.print'):
      io_module.IO('tcp://127.0.0.1:5678', 'tcp://127.0.0.1:1234', el)

  def flag_calls(self):
    return [
      c for c in self.calls.helicsFederateInfoSetFlagOption.call_args_list
      if c.args[1] == h.helics_flag_reentrant
    ]

  def test_absent_sets_nothing(self):
    self.build()

    self.assertEqual(self.flag_calls(), [])

  def test_false_sets_nothing(self):
    self.build('<reentrant>false</reentrant>')

    self.assertEqual(self.flag_calls(), [])

  def test_true_sets_flag_before_the_federate_is_created(self):
    self.build('<reentrant>true</reentrant>')

    calls = self.flag_calls()

    self.assertEqual(len(calls), 1)
    self.assertEqual(calls[0].args[0], self.calls.helicsCreateFederateInfo.return_value)
    self.assertIs(calls[0].args[2], True)

    names = [c[0] for c in self.calls.mock_calls]
    flag  = max(
      i for i, c in enumerate(self.calls.mock_calls)
      if c[0] == 'helicsFederateInfoSetFlagOption' and c.args[1] == h.helics_flag_reentrant
    )

    self.assertLess(flag, names.index('helicsCreateCombinationFederate'))


class FailedRunTest(Base):
  # main() as the CPU module runs it. The HELICS thread of each device fails
  # in enterExecutingMode with the error given for it, or blocks there for
  # None, as it does while it waits for the rest of the federation.
  def run_main(self, *devices):
    errors = {name: error for name, _, error in devices}

    def enter(fed):
      error = errors[names[fed]]

      if error is None:
        threading.Event().wait()

      raise error

    names = {}

    def create(name, _):
      fed = mock.Mock(name=name)
      names[fed] = name
      return fed

    self.calls.helicsCreateCombinationFederate.side_effect = create
    self.calls.helicsFederateEnterExecutingMode.side_effect = enter

    result = {}
    handler = {}

    with tempfile.TemporaryDirectory() as tmp:
      path = os.path.join(tmp, 'config.xml')

      with open(path, 'w') as f:
        f.write('<ot-sim>' + ''.join(CONFIG.format(name=n, extra=x) for n, x, _ in devices) + '</ot-sim>')

      def target():
        try:
          io_module.main()
          result['code'] = None
        except SystemExit as ex:
          result['code'] = ex.code

      def signal(_, h):
        handler['h'] = h

      with mock.patch('sys.argv', ['ot-sim-io-module', path]), \
          mock.patch('builtins.print'), mock.patch('threading.excepthook'), \
          mock.patch('signal.signal', signal):
        # main() waits for SIGINT, so run it aside and give up after a while
        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        thread.join(5)

        if thread.is_alive():
          handler['h']()
          thread.join(5)

    return result.get('code', 'hung')

  def destroyed(self):
    return [c.args[0]._mock_name for c in self.calls.helicsFederateDestroy.call_args_list]

  def test_reentrant_failure_exits_to_be_restarted(self):
    for error in [
      h.HelicsException('[-1] Duplicate Publication names (test-io/x)'),
      h.HelicsException('[-1] Unable to connect to broker->unable to register federate'),
      RuntimeError('anything else'),
    ]:
      with self.subTest(error=str(error)):
        self.calls.reset_mock()

        self.assertEqual(self.run_main(('a', '<reentrant>true</reentrant>', error)), 1)
        self.assertEqual(self.destroyed(), ['a'])

  def test_failure_when_not_reentrant_keeps_running(self):
    error = h.HelicsException('[-1] Duplicate Publication names (test-io/x)')

    for extra in ['', '<reentrant>false</reentrant>']:
      with self.subTest(extra=extra):
        self.calls.reset_mock()

        # stays up until SIGINT, as before
        self.assertIsNone(self.run_main(('a', extra, error)))
        self.assertEqual(self.destroyed(), [])

  def test_two_reentrant_devices_exit_together(self):
    error = RuntimeError('anything else')

    code = self.run_main(
      ('a', '<reentrant>true</reentrant>', None),
      ('b', '<reentrant>true</reentrant>', error),
    )

    self.assertEqual(code, 1)
    self.assertEqual(self.destroyed(), ['b'])
    self.assertEqual(io_module.Subscriber.return_value.stop.call_count, 2)

  def test_device_that_is_not_reentrant_keeps_the_others_running(self):
    error = RuntimeError('anything else')

    code = self.run_main(
      ('a', '', None),
      ('b', '<reentrant>true</reentrant>', error),
    )

    self.assertIsNone(code)
    self.assertEqual(self.destroyed(), [])


# main() with two reentrant io blocks and the real message bus classes, whose
# threads keep the process alive unless they are stopped. The federate of the
# second block fails in enterExecutingMode, the first blocks there.
MODULE = textwrap.dedent('''
  import sys, threading

  from unittest import mock

  import helics as h

  from otsim.io import io as io_module

  calls = mock.Mock()

  for name in dir(h):
    if name.startswith('helics') and callable(getattr(h, name)):
      mock.patch.object(h, name, getattr(calls, name)).start()

  entered = []

  def enter(*_):
    entered.append(True)

    if len(entered) == 2:
      raise h.HelicsException('[-1] Duplicate Publication names (b/x)')

    threading.Event().wait()

  calls.helicsFederateEnterExecutingMode.side_effect = enter

  io_module.main()
''')


class FailedRunProcessTest(unittest.TestCase):
  def test_two_devices_exit(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = os.path.join(tmp, 'config.xml')

      with open(path, 'w') as f:
        f.write('<ot-sim>' + ''.join(CONFIG.format(name=n, extra='<reentrant>true</reentrant>') for n in 'ab') + '</ot-sim>')

      env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))

      try:
        result = subprocess.run(
          [sys.executable, '-c', MODULE, path],
          env=env, capture_output=True, text=True, timeout=30,
        )
      except subprocess.TimeoutExpired:
        self.fail('the module did not exit within 30 s')

    self.assertEqual(result.returncode, 1, result.stderr)
    self.assertIn('exiting to be restarted', result.stdout)


if __name__ == '__main__':
  unittest.main()
