"""The ground truth module exits when it can't send to Elastic.

Run from src/python with: python3 -m unittest discover -s tests

The Elastic calls are replaced, so no Elastic is needed. The message bus is
real: the test publishes status messages to the module's subscriber.
"""

import json, os, subprocess, sys, tempfile, time, unittest, zmq


MODULE = '''
import sys

from unittest import mock

import requests

from otsim.ground_truth import ground_truth

mock.patch.object(requests, 'put').start()
mock.patch.object(requests, 'post', side_effect=requests.ConnectionError('refused')).start()

ground_truth.main()
'''

STATUS = {
  'version':  'v1',
  'kind':     'Status',
  'metadata': {'sender': 'test'},
  'contents': {'measurements': [{'tag': 'bus.voltage', 'value': 1.0, 'ts': 0}]},
}


class SendFailureTest(unittest.TestCase):
  def test_exits_when_a_post_fails(self):
    ctx = zmq.Context()
    pub = ctx.socket(zmq.PUB)
    pub.setsockopt(zmq.LINGER, 0)
    port = pub.bind_to_random_port('tcp://127.0.0.1')

    with tempfile.TemporaryDirectory() as tmp:
      path = os.path.join(tmp, 'config.xml')

      with open(path, 'w') as f:
        f.write(f'''
          <ot-sim>
            <message-bus><pub-endpoint>tcp://127.0.0.1:{port}</pub-endpoint></message-bus>
            <ground-truth/>
          </ot-sim>
        ''')

      env  = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
      proc = subprocess.Popen([sys.executable, '-c', MODULE, path], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

      try:
        deadline = time.monotonic() + 30

        # Publish until the module exits: the first messages go out before
        # its subscriber has connected.
        while proc.poll() is None and time.monotonic() < deadline:
          pub.send_multipart([b'RUNTIME', json.dumps(STATUS).encode()])
          time.sleep(0.2)

        if proc.poll() is None:
          self.fail('the module did not exit within 30 s')

        output = proc.stdout.read()

        self.assertEqual(proc.returncode, 1, output)
        self.assertIn('refused', output)
      finally:
        proc.kill()
        proc.wait()
        proc.stdout.close()
        pub.close()
        ctx.term()


if __name__ == '__main__':
  unittest.main()
