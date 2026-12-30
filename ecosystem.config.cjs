// pm2 process file for Jane.
//   pm2 start ecosystem.config.cjs && pm2 save
// Expects the venv at .venv beside bot.py (see docs/deployment.md).
const path = require("path");

module.exports = {
  apps: [
    {
      name: "jane",
      cwd: __dirname,
      script: path.join(__dirname, "bot.py"),
      interpreter: path.join(__dirname, ".venv", "bin", "python"),
      env: {
        PYTHONUNBUFFERED: "1",
        // Intentional restarts (auto-update, restart commands) exit with
        // code 75 and leave pm2 to start Jane again.
        JANE_SUPERVISOR_MANAGED: "1",
      },
      autorestart: true,
      // Exit code 0 is a deliberate clean shutdown, so leave her stopped,
      // matching systemd's Restart=on-failure.
      stop_exit_codes: [0],
      exp_backoff_restart_delay: 2000,
      max_restarts: 1000000,
      min_uptime: "30s",
      // Jane treats SIGTERM as a clean shutdown request. pm2's default is
      // SIGINT with a 1.6s timeout, which is too short for her.
      kill_signal: "SIGTERM",
      kill_timeout: 45000,
    },
  ],
};
