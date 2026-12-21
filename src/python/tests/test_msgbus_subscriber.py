"""Stopping a message bus Subscriber and dropping a bad envelope.

Run from src/python with: python3 -m unittest discover -s tests
"""

import json, os, queue, subprocess, sys, textwrap, time, unittest, zmq

from otsim.msgbus.subscriber import Subscriber


# Starts and stops a Subscriber many times. Its thread is not a daemon thread,
# so a stop that leaves it running keeps the process from exiting.
MODULE = textwrap.dedent('''
  import threading

  from otsim.msgbus.subscriber import Subscriber

  for i in range(200):
    subscriber = Subscriber('tcp://127.0.0.1:5999')
    subscriber.start('RUNTIME')

    stop = threading.Thread(target=subscriber.stop, daemon=True)
    stop.start()
    stop.join(5)

    if stop.is_alive():
      print(f'stop {i} did not return', flush=True)
      break
''')


class SubscriberTest(unittest.TestCase):
  def test_stop_ends_the_thread(self):
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))

    try:
      result = subprocess.run(
        [sys.executable, '-c', MODULE], env=env, capture_output=True, text=True, timeout=60,
      )
    except subprocess.TimeoutExpired as ex:
      self.fail(f'the process did not exit within 60 s: {ex.stdout}')

    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(result.stdout, '')
    self.assertEqual(result.stderr, '')

  def test_drops_an_unparsable_envelope(self):
    ctx = zmq.Context()
    pub = ctx.socket(zmq.PUB)
    pub.setsockopt(zmq.LINGER, 0)
    port = pub.bind_to_random_port('tcp://127.0.0.1')

    received = queue.Queue()

    subscriber = Subscriber(f'tcp://127.0.0.1:{port}')
    subscriber.add_status_handler(lambda env: received.put(env['contents']['n']))
    subscriber.start('RUNTIME')

    def status(n):
      return json.dumps({'kind': 'Status', 'contents': {'n': n}}).encode()

    try:
      # Publish until the first message arrives: the first ones go out before
      # the subscriber has connected.
      deadline = time.monotonic() + 10
      while received.empty() and time.monotonic() < deadline:
        pub.send_multipart([b'RUNTIME', status(1)])
        time.sleep(0.1)

      self.assertEqual(received.get(timeout=1), 1)

      # The body is the topic again, as seen when two threads send on one pusher.
      pub.send_multipart([b'RUNTIME', b'RUNTIME'])
      pub.send_multipart([b'RUNTIME', status(2)])

      while (n := received.get(timeout=5)) == 1:
        pass

      self.assertEqual(n, 2)
    finally:
      subscriber.stop()
      pub.close()
      ctx.term()


if __name__ == '__main__':
  unittest.main()
