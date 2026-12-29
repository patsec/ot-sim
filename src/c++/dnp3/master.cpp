#include <iostream>

#include "master.hpp"

#include "fmt/format.h"

namespace otsim {
namespace dnp3 {

// These two bits mean the same for every kind of point.
static bool HasNoValue(const opendnp3::Flags& flags) {
  return flags.IsSet(opendnp3::BinaryQuality::RESTART) || flags.IsSet(opendnp3::BinaryQuality::COMM_LOST);
}

Master::Master(std::string id, Pusher pusher) : id(id), pusher(pusher) {}

void Master::HandleMsgBusUpdate(const otsim::msgbus::Envelope<otsim::msgbus::Update>& env) {
  auto sender = otsim::msgbus::GetEnvelopeSender(env);

  if (sender == id) {
    return;
  }

  for (auto &p : env.contents.updates) {
    if (WriteBinary(p.tag, p.value)) {
      continue;
    }

    WriteAnalog(p.tag, p.value);
  }
}

void Master::Process(const opendnp3::HeaderInfo& info, const opendnp3::ICollection<opendnp3::Indexed<opendnp3::Binary>>& values) {
  values.ForeachItem([&](const opendnp3::Indexed<opendnp3::Binary>& value) {
    if (HasNoValue(value.value.flags)) {
      PushInvalid({GetBinaryTag(value.index)});
      return;
    }

    const char* gvar = opendnp3::GroupVariationSpec().to_string(info.gv);

    if (debug) {
      std::cout << fmt::format("[{}] BOOLEAN INPUT   GV:ADDR:VALUE:TIME = {}:{}:{}:{}", id, gvar, value.index, value.value.value, value.value.time.value) << std::endl;
    }

    auto tag = GetBinaryTag(value.index);

    if (!tag.empty()) {
      if (debug) {
        std::cout << fmt::format("[{}] setting tag {} to {}", id, tag, value.value.value) << std::endl;
      }

      otsim::msgbus::Points points;
      points.push_back(otsim::msgbus::Point{tag, value.value.value ? 1.0 : 0.0, value.value.time.value});

      otsim::msgbus::Status contents = {.measurements = points};
      auto env = otsim::msgbus::NewEnvelope(id, contents);

      pusher->Push("RUNTIME", env);
    } else {
      std::cout << fmt::format("[{}] data manager in master missing tag for binary input at address {}", id, value.index) << std::endl;
    }
  });
}

void Master::Process(const opendnp3::HeaderInfo& info, const opendnp3::ICollection<opendnp3::Indexed<opendnp3::BinaryOutputStatus>>& values) {
  values.ForeachItem([&](const opendnp3::Indexed<opendnp3::BinaryOutputStatus>& value) {
    if (HasNoValue(value.value.flags)) {
      PushInvalid({GetBinaryTag(value.index, true)});
      return;
    }

    const char* gvar = opendnp3::GroupVariationSpec().to_string(info.gv);

    if (debug) {
      std::cout << fmt::format("[{}] BOOLEAN OUTPUT  GV:ADDR:VALUE:TIME = {}:{}:{}:{}", id, gvar, value.index, value.value.value, value.value.time.value) << std::endl;
    }

    auto tag = GetBinaryTag(value.index, true);

    if (!tag.empty()) {
      if (debug) {
        std::cout << fmt::format("[{}] setting tag {} to {}", id, tag, value.value.value) << std::endl;
      }

      otsim::msgbus::Points points;
      points.push_back(otsim::msgbus::Point{tag, value.value.value ? 1.0 : 0.0, value.value.time.value});

      otsim::msgbus::Status contents = {.measurements = points};
      auto env = otsim::msgbus::NewEnvelope(id, contents);

      pusher->Push("RUNTIME", env);
    } else {
      std::cout << fmt::format("[{}] data manager in master missing tag for binary output at address {}", id, value.index) << std::endl;
    }
  });
}

void Master::Process(const opendnp3::HeaderInfo& info, const opendnp3::ICollection<opendnp3::Indexed<opendnp3::Analog>>& values) {
  values.ForeachItem([&](const opendnp3::Indexed<opendnp3::Analog>& value) {
    if (HasNoValue(value.value.flags)) {
      PushInvalid({GetAnalogTag(value.index)});
      return;
    }

    const char* gvar = opendnp3::GroupVariationSpec().to_string(info.gv);

    if (debug) {
      std::cout << fmt::format("[{}] ANALOG INPUT    GV:ADDR:VALUE:TIME = {}:{}:{}:{}", id, gvar, value.index, value.value.value, value.value.time.value) << std::endl;
    }

    auto tag = GetAnalogTag(value.index);

    if (!tag.empty()) {
      if (debug) {
        std::cout << fmt::format("[{}] setting tag {} to {}", id, tag, value.value.value) << std::endl;
      }

      otsim::msgbus::Points points;
      points.push_back(otsim::msgbus::Point{tag, value.value.value, value.value.time.value});

      otsim::msgbus::Status contents = {.measurements = points};
      auto env = otsim::msgbus::NewEnvelope(id, contents);

      pusher->Push("RUNTIME", env);
    } else {
      std::cout << fmt::format("[{}] data manager in master missing tag for analog input at address {}", id, value.index) << std::endl;
    }
  });
}

void Master::Process(const opendnp3::HeaderInfo& info, const opendnp3::ICollection<opendnp3::Indexed<opendnp3::AnalogOutputStatus>>& values) {
  values.ForeachItem([&](const opendnp3::Indexed<opendnp3::AnalogOutputStatus>& value) {
    if (HasNoValue(value.value.flags)) {
      PushInvalid({GetAnalogTag(value.index, true)});
      return;
    }

    const char* gvar = opendnp3::GroupVariationSpec().to_string(info.gv);

    if (debug) {
      std::cout << fmt::format("[{}] ANALOG OUTPUT   GV:ADDR:VALUE:TIME = {}:{}:{}:{}", id, gvar, value.index, value.value.value, value.value.time.value) << std::endl;
    }

    auto tag = GetAnalogTag(value.index, true);

    if (!tag.empty()) {
      if (debug) {
        std::cout << fmt::format("[{}] setting tag {} to {}", id, tag, value.value.value) << std::endl;
      }

      otsim::msgbus::Points points;
      points.push_back(otsim::msgbus::Point{tag, value.value.value, value.value.time.value});

      otsim::msgbus::Status contents = {.measurements = points};
      auto env = otsim::msgbus::NewEnvelope(id, contents);

      pusher->Push("RUNTIME", env);
    } else {
      std::cout << fmt::format("[{}] data manager in master missing tag for analog output at address {}", id, value.index) << std::endl;
    }
  });
}

void Master::OnTaskComplete(const opendnp3::TaskInfo& info) {
  if (info.result == opendnp3::TaskCompletion::FAILURE_RESPONSE_TIMEOUT) {
    timedOut = true;
    PushAllInvalid();
  } else if (info.result == opendnp3::TaskCompletion::SUCCESS && timedOut) {
    // Event scans only bring points that changed, so read them all once.
    timedOut = false;
    master->ScanClasses(opendnp3::ClassField(opendnp3::ClassField::CLASS_0), shared_from_this());
  }
}

void Master::PushAllInvalid() {
  std::vector<std::string> tags;

  for (const auto& addrToTag : {binaryInputTags, binaryOutputTags, analogInputTags, analogOutputTags}) {
    for (const auto& kv : addrToTag) {
      tags.push_back(kv.second);
    }
  }

  PushInvalid(tags);
}

void Master::PushInvalid(const std::vector<std::string>& tags) {
  otsim::msgbus::Status contents = {.invalid = tags};
  auto env = otsim::msgbus::NewEnvelope(id, contents);

  pusher->Push("RUNTIME", env);
}

} // namespace dnp3
} // namespace otsim
