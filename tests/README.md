# Offline regression tests

Run the standard-library test suite from the repository root:

```sh
python -m unittest discover -s tests -v
```

No credentials, running Home Assistant server, or heater are required. Dependency
doubles are scoped to each module import. MQTT connections and heater commands
are mocked; the tests never contact the heater or AWS. The temperature tests
exercise both the native HA API and the legacy compatibility aliases.

## Optional tests with real Home Assistant dependencies

Use an environment with Home Assistant **2026.11 or newer** and the integration's
`paho-mqtt` dependency installed. Run this file separately so older tests' global
dependency doubles cannot replace the real libraries:

```sh
KOMECO_REAL_HA_TESTS=1 python -m unittest discover -s tests -p test_ha_runtime.py -v
```

These tests use the real `WaterHeaterEntity`, temperature conversion, HA executor,
and Paho TLS initialization. They do **not** start an HA server, make MQTT/network
connections, call cloud APIs, or send heater commands. They verify Celsius and
Fahrenheit state/capability values, certificate and hostname verification, and
TLS initialization off the event-loop thread.

The optional runtime tests are skipped by default. They were also exercised in a
separate Python process using the installed HA 2026.11.3 dependencies, with the
checkout supplied in memory: no installation, production configuration writes,
or service restart was needed. This is not a substitute for an approved live
integration deployment and subsequent real-device observation.
