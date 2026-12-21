from __future__ import annotations

import json, sys, threading, typing, zmq

from otsim.msgbus.envelope import Envelope

status_handler = typing.Callable[[Envelope], None]
update_handler = typing.Callable[[Envelope], None]

class Subscriber:
  def __init__(self: Subscriber, endpoint: str):
    self.status_handlers: typing.List[status_handler] = []
    self.update_handlers: typing.List[update_handler] = []

    self.running = False

    self.ctx    = zmq.Context()
    self.socket = self.ctx.socket(zmq.SUB)

    self.socket.connect(endpoint)
    self.socket.setsockopt(zmq.LINGER, 0)

  def add_status_handler(self: Subscriber, handler: status_handler) -> None:
    self.status_handlers.append(handler)

  def add_update_handler(self: Subscriber, handler: update_handler) -> None:
    self.update_handlers.append(handler)

  def start(self: Subscriber, topic: str) -> None:
    self.running = True

    self.thread = threading.Thread(target=self.__run, args=(topic,))
    self.thread.start()

  def stop(self: Subscriber) -> None:
    self.running = False

    # Ending the context wakes the thread, which closes its socket; term()
    # returns once it has. ZeroMQ sockets must not be closed from another
    # thread.
    self.ctx.term()

    self.thread.join()

  def __run(self: Subscriber, topic: str) -> None:
    try:
      self.socket.setsockopt(zmq.SUBSCRIBE, topic.encode())

      while self.running:
        data = self.socket.recv_multipart()

        # this should never happen...
        if data[0].decode() != topic:
          continue

        # Drop a bad envelope rather than let it end the thread.
        try:
          env = json.loads(data[1])
        except ValueError:
          print(f'ERROR: dropping unparsable envelope on topic {topic}', file=sys.stderr, flush=True)
          continue

        if env['kind'] == 'Status':
          for handler in self.status_handlers:
            handler(env)
        elif env['kind'] == 'Update':
          for handler in self.update_handlers:
            handler(env)
    except zmq.ContextTerminated:
      pass
    finally:
      self.socket.close()