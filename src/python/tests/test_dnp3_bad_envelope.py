"""The DNP3 module drops a message it can't parse and keeps running.

Run from src/python with: python3 -m unittest discover -s tests

Needs ot-sim-dnp3-module on the PATH. The test publishes a RUNTIME message
whose body is the topic again, as seen when two threads send on one pusher.
"""

import os, socket, subprocess, tempfile, time, unittest, zmq


class BadEnvelopeTest(unittest.TestCase):
  def test_survives_an_unparsable_envelope(self):
    ctx = zmq.Context()
    pub = ctx.socket(zmq.PUB)
    pub.setsockopt(zmq.LINGER, 0)
    port = pub.bind_to_random_port('tcp://127.0.0.1')

    with socket.socket() as s:
      s.bind(('127.0.0.1', 0))
      dnp3 = s.getsockname()[1]

    with tempfile.TemporaryDirectory() as tmp:
      path = os.path.join(tmp, 'config.xml')
      out  = os.path.join(tmp, 'output.log')

      with open(path, 'w') as f:
        f.write(f'''
          <ot-sim>
            <message-bus><pub-endpoint>tcp://127.0.0.1:{port}</pub-endpoint></message-bus>
            <dnp3 name="dnp3-outstation" mode="server">
              <endpoint>127.0.0.1:{dnp3}</endpoint>
              <outstation name="outstation"/>
            </dnp3>
          </ot-sim>
        ''')

      with open(out, 'w') as log:
        proc = subprocess.Popen(['ot-sim-dnp3-module', path], stdout=log, stderr=subprocess.STDOUT)

      try:
        deadline = time.monotonic() + 30

        # Publish until the module logs the drop: the first messages go out
        # before its subscriber has connected.
        while proc.poll() is None and time.monotonic() < deadline:
          pub.send_multipart([b'RUNTIME', b'RUNTIME'])
          time.sleep(0.2)

          with open(out) as f:
            if 'dropping unparsable envelope' in f.read():
              break

        time.sleep(1)

        with open(out) as f:
          output = f.read()

        self.assertIsNone(proc.poll(), output)
        self.assertIn('dropping unparsable envelope', output)
      finally:
        proc.kill()
        proc.wait()
        pub.close()
        ctx.term()


if __name__ == '__main__':
  unittest.main()
