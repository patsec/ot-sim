"""The io module exits when one of its <io> blocks fails to start.

Run from src/python with: python3 -m unittest discover -s tests

The HELICS calls are replaced, so no broker is needed. The message bus classes
are the real ones, since their threads are what kept the process alive.
"""

import os, subprocess, sys, tempfile, textwrap, unittest


# Runs main() with <n> io blocks; the federate of the last one is refused. The
# federates that do start block in enterExecutingMode, as they would while
# waiting for the rest of the federation.
MODULE = textwrap.dedent('''
  import sys, threading

  from unittest import mock

  import helics as h

  from otsim.io import io as io_module

  calls = mock.Mock()

  for name in dir(h):
    if name.startswith('helics') and callable(getattr(h, name)):
      mock.patch.object(h, name, getattr(calls, name)).start()

  calls.helicsFederateEnterExecutingMode.side_effect = lambda *_: threading.Event().wait()

  results = [mock.Mock() for _ in range(int(sys.argv[2]) - 1)]

  def create(*_):
    if results:
      return results.pop(0)

    raise h.HelicsException('[-1] broker responded with error: already in initialization mode')

  calls.helicsCreateCombinationFederate.side_effect = create

  sys.argv = sys.argv[:2]
  io_module.main()
''')

IO = '''
<io name="{name}">
  <broker-endpoint>127.0.0.1</broker-endpoint>
  <federate-name>{name}</federate-name>
  <subscription>
    <key>Source/bus.voltage</key>
    <type>double</type>
    <tag>bus.voltage</tag>
  </subscription>
</io>
'''


class StartFailureTest(unittest.TestCase):
  def run_module(self, blocks):
    with tempfile.TemporaryDirectory() as tmp:
      path = os.path.join(tmp, 'config.xml')

      with open(path, 'w') as f:
        f.write('<ot-sim>' + ''.join(IO.format(name=f'io-{i}') for i in range(blocks)) + '</ot-sim>')

      env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))

      try:
        return subprocess.run(
          [sys.executable, '-c', MODULE, path, str(blocks)],
          env=env, capture_output=True, text=True, timeout=30,
        )
      except subprocess.TimeoutExpired:
        self.fail(f'the module did not exit within 30 s with {blocks} io block(s)')

  def test_exits_with_the_error(self):
    for blocks in [1, 2, 3]:
      with self.subTest(blocks=blocks):
        result = self.run_module(blocks)

        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('already in initialization mode', result.stderr)


if __name__ == '__main__':
  unittest.main()
