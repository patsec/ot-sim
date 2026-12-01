"""Stopping a message bus Subscriber.

Run from src/python with: python3 -m unittest discover -s tests
"""

import os, subprocess, sys, textwrap, unittest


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


if __name__ == '__main__':
  unittest.main()
