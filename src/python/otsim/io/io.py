from __future__ import annotations

import json, signal, sys, threading, typing

import otsim.msgbus.envelope as envelope
import xml.etree.ElementTree as ET

from collections import defaultdict

from otsim.helics_helper     import DEBUG, DataType, Endpoint, HelicsFederate, Message, Publication, Subscription
from otsim.msgbus.envelope   import Envelope, MetricKind, Point
from otsim.msgbus.metrics    import MetricsPusher
from otsim.msgbus.pusher     import Pusher
from otsim.msgbus.subscriber import Subscriber


class IO(HelicsFederate):
  def get_tag(key: str, tag: str) -> str:
    if tag: return tag

    tag = key.split('/')

    if len(tag) > 1:
      return tag[1]
    else:
      return tag[0]


  def get_type(typ: str) -> DataType:
    if typ == 'boolean':
      return DataType.boolean
    elif typ == 'double':
      return DataType.double
    elif typ == 'vector':
      return DataType.vector
    else:
      return None


  def __init__(self: IO, pub: str, pull: str, el: ET.Element):
    # mutex to protect access to updated values dictionary
    self.mutex = threading.Lock()
    # map updated tags --> values
    self.updated: typing.Dict[str, float] = {}

    # map ot-sim tags --> last value sent in a status message
    self.sent: typing.Dict[str, float] = {}
    # number of status rounds so far
    self.steps = 0

    # map HELICS topics --> ot-sim tags
    self.tags: typing.Dict[str, str] = {}
    # map ot-sim tags -- HELICS topics
    self.keys: typing.Dict[str, str] = {}
    # map HELICS topics --> HELICS pub
    self.pubs: typing.Dict[str, Publication] = {}
    # map HELICS topics --> HELICS sub
    self.subs: typing.Dict[str, Subscription] = {}
    # map ot-sim tags --> list of HELICS topic and endpoint
    self.eps: typing.Dict[str, typing.List[typing.Dict]] = defaultdict(list)

    self.name = el.get('name', default='ot-sim-io')

    broker    = el.findtext('broker-endpoint',    default='127.0.0.1')
    log_level = el.findtext('federate-log-level', default='SUMMARY')

    HelicsFederate.federate_info_core_init_string = f'--federates=1 --broker={broker} --loglevel={log_level}'
    HelicsFederate.federate_info_log_level        = log_level

    name = el.findtext('federate-name', default=self.name)

    HelicsFederate.federate_name = name

    # Join the federation again under the same name after a restart.
    self.reentrant = el.findtext('reentrant', default='false').strip().lower() in ['true', 'yes', '1']

    HelicsFederate.federate_info_reentrant = self.reentrant

    # what ended the HELICS thread, if it failed
    self.error: typing.Optional[Exception] = None

    start = el.findtext('start-time', default=1)
    end   = el.findtext('end-time',   default=3600)

    HelicsFederate.start_time = int(start)
    HelicsFederate.end_time   = int(end)

    # Take up the publications of a federate that rejoined the federation.
    reconnectable = el.findtext('reconnectable', default='false').strip()

    HelicsFederate.federate_info_reconnectable = reconnectable.lower() in ['true', 'yes', '1']

    real_time = el.findtext('real-time', default='true')

    HelicsFederate.federate_info_real_time = real_time.lower() in ['true', 'yes', '1']

    step  = float(el.findtext('step-time', default=1))
    delta = HelicsFederate.federate_info_time_delta

    # HELICS cannot grant times closer together than the time delta.
    assert step >= delta, f'step-time {step} is less than the minimum of {delta} seconds'

    HelicsFederate.step_time = step

    self.full_status_steps = int(el.findtext('full-status-steps', default=60))
    assert self.full_status_steps > 0, f'full-status-steps {self.full_status_steps} must be greater than 0'

    for s in el.findall('subscription'):
      key = s.findtext('key')
      typ = IO.get_type(s.findtext('type'))
      tag = IO.get_tag(key, s.findtext('tag'))

      s = Subscription(key, typ)

      HelicsFederate.subscriptions.append(s)

      self.tags[key] = tag
      self.keys[tag] = key
      self.subs[key] = s

    for p in el.findall('publication'):
      key = p.findtext('key')
      typ = IO.get_type(p.findtext('type'))
      tag = IO.get_tag(key, p.findtext('tag'))

      p = Publication(key, typ)

      HelicsFederate.publications.append(p)

      self.tags[key] = tag
      self.keys[tag] = key
      self.pubs[key] = p

    need_endpoint = False

    for e in el.findall('endpoint'):
      need_endpoint = True

      endpoint_name = e.get('name')
      assert endpoint_name

      for t in e.findall('tag'):
        tag = t.text
        key = t.get('key', default=tag)

        self.eps[tag].append({'topic': key, 'endpoint': endpoint_name})

    if need_endpoint:
      # We only need a single endpoint in this HELICS federate to send updates
      # over. The name doesn't really matter since we'll never be receiving
      # updates, just sending them.
      HelicsFederate.endpoints.append(Endpoint("updates"))

    HelicsFederate.__init__(self, module_name=self.name)

    pub_endpoint  = el.findtext('pub-endpoint',  default=pub)
    pull_endpoint = el.findtext('pull-endpoint', default=pull)

    self.subscriber = Subscriber(pub_endpoint)
    self.pusher     = Pusher(pull_endpoint)
    self.metrics    = MetricsPusher()

    self.subscriber.add_update_handler(self.handle_msgbus_update)
    self.metrics.new_metric(MetricKind.COUNTER, 'status_count',            'number of OT-sim status messages generated')
    self.metrics.new_metric(MetricKind.COUNTER, 'update_count',            'number of OT-sim update messages processed')
    self.metrics.new_metric(MetricKind.COUNTER, 'helics_sub_count',        'number of HELICS subscriptions processed')
    self.metrics.new_metric(MetricKind.COUNTER, 'helics_pub_update_count', 'number of HELICS publication-based updates generated')


  def start(self: IO):
    # these already run in a thread
    self.subscriber.start('RUNTIME')
    self.metrics.start(self.pusher, self.name)

    # run HELICS helper in a thread
    self.thread = threading.Thread(target=self.run_helics, daemon=True)
    self.thread.start()


  def run_helics(self: IO):
    try:
      self.run()
    except Exception as ex:
      self.error = ex
      raise


  def stop(self: IO):
    self.subscriber.stop()
    self.metrics.stop()


  def handle_msgbus_update(self: IO, env: Envelope):
    update = envelope.update_from_envelope(env)

    if update:
      self.metrics.incr_metric('update_count')

      with self.mutex:
        for point in update['updates']:
          self.updated[point['tag']] = point['value']


  def action_subscriptions(self: IO, data: typing.Dict, _):
    '''published subcribed data as status message to message bus'''

    points: typing.List[Point] = []

    # Every value goes out on each Nth step and only the changed ones in
    # between, so thousands of steady tags are not sent to every module.
    full = self.steps % self.full_status_steps == 0
    self.steps += 1

    for k, v in data.items():
      tag = self.tags[k]

      if not tag or v is None: continue

      if isinstance(v, list):
        for i, x in enumerate(v):
          element = f'{tag}_{i}'
          value   = float(x)

          if not full and self.sent.get(element) == value: continue

          self.sent[element] = value
          points.append({'tag': element, 'value': value, 'ts': 0})
      else:
        value = float(v)

        if not full and self.sent.get(tag) == value: continue

        self.sent[tag] = value
        points.append({'tag': tag, 'value': value, 'ts': 0})

    self.metrics.incr_metric_by('helics_sub_count', len(data))

    if len(points) > 0:
      env = envelope.new_status_envelope(self.name, {'measurements': points})
      self.pusher.push('RUNTIME', env)
      self.metrics.incr_metric('status_count')


  def action_publications(self: IO, data: typing.Dict, _):
    '''publish any update messages that have come in to HELICS'''

    with self.mutex:
      for k in data.keys():
        tag = self.tags[k]

        if tag and tag in self.updated:
          pub   = self.pubs[k]
          value = self.updated[tag]

          self.log(f'updating federate topic {k} to {value}')

          if pub.type == DataType.boolean:
            data[k] = bool(value)
          elif pub.type == DataType.double:
            data[k] = float(value)
          else:
            continue

          self.metrics.incr_metric('helics_pub_update_count')

      self.updated.clear()


  def action_endpoints_send(self: IO, endpoints: typing.Dict, ts: int):
    '''send any update messages that have come in to HELICS'''

    if DEBUG:
      self.log('checking for queued messages to send to remote endpoints')

    with self.mutex:
      # key is endpoint name, value is list of dictionaries representing updates
      data = defaultdict(list)

      for tag in self.updated:
        if DEBUG:
          self.log(f'tag {tag} has been updated')

        if tag in self.eps:
          if DEBUG:
            self.log(f'remote endpoint(s) found for tag {tag}')

          for ep in self.eps[tag]:
            endpoint = ep['endpoint']
            key      = ep['topic']
            value    = self.updated[tag]

            if DEBUG:
              self.log(f'updating federate topic {key} to {value} in remote endpoint {endpoint}')

            data[endpoint].append({'tag': key, 'value': value})
        elif DEBUG:
          self.log(f'tag {tag} not configured for any remote endpoints')

      for endpoint, data in data.items():
        data = json.dumps(data)

        self.log(f'sending {data} to endpoint {endpoint}')

        endpoints['updates'].append(Message(destination=endpoint, time=ts, data=data))

      self.updated.clear()


  def action_endpoints_recv(self: IO, endpoints: typing.Dict, ts: int):
    pass


def main():
  if len(sys.argv) < 2:
    print('no config file provided')
    sys.exit(1)

  tree = ET.parse(sys.argv[1])

  root = tree.getroot()
  assert root.tag == 'ot-sim'

  mb = root.find('message-bus')

  if mb:
    pub  = mb.findtext('pub-endpoint')
    pull = mb.findtext('pull-endpoint')
  else:
    pub  = 'tcp://127.0.0.1:5678'
    pull = 'tcp://127.0.0.1:1234'

  devices: typing.List[IO] = []

  for io in root.findall('io'):
    try:
      device = IO(pub, pull, io)
    except BaseException:
      # The message bus threads of the devices started so far would keep the
      # process alive, and it would hang instead of exiting with the error.
      for started in devices:
        started.stop()

      raise

    device.start()

    devices.append(device)
  
  waiter = threading.Event()

  def handler(*_):
    waiter.set()

  signal.signal(signal.SIGINT, handler)

  # A reentrant federate can join again after the CPU module restarted the
  # module, so when its HELICS thread fails, exit to be restarted. The restart
  # takes down every device of the module, so do it only when all of them can
  # join again; otherwise a failed device stays stopped as before.
  restart = all(device.reentrant for device in devices)

  def failed() -> typing.List[IO]:
    return [device for device in devices if device.error is not None] if restart else []

  while not waiter.wait(1):
    if failed():
      break

  stopped = failed()

  # The restart takes down every device, so all of them leave the federation.
  # Disconnecting a healthy device's federate ends its HELICS thread.
  if stopped:
    for device in devices:
      device.disconnect()

    for device in devices:
      device.thread.join()

  for device in devices:
    device.stop()

  if stopped:
    for device in stopped:
      print(f'HELICS federate of {device.name} failed, exiting to be restarted: {device.error}', flush=True)

    sys.exit(1)
