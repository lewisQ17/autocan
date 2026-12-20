"""AutoCAN extras: adapter doctor, garage, maintenance reminders, export center, log converters, integrations (MQTT/HTTP/InfluxDB),
GPS + GPX/KML, virtual dyno, lap timer, user alerts, mode 06 view, "kan ik doorrijden" advice, log bookmark, sample-rate reporting.

Entry points: `extras.routes.build_manager(session)` + `extras.routes.add_routes(app, session)` (see routes.py). The package never
imports the Session class: everything is injected (manager.Deps), so each part is testable without a car."""
