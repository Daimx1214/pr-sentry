# Trap Pack — status

Source: official Agentware kickoff email from official@agentwarehack.com
("Agentware is live: your Trap Pack and the submission form", Fri Nov 27, 2026, 23:01 PKT),
which contains the "Get the Trap Pack" button. The brief (agentwarehack.com/brief) confirms
the pack was also released on the Hackathon Raptors Discord at kickoff.

Status on Sat Nov 28, 2026 (build shift 1): the button's destination is a tracked redirect
link in the email; it could not be resolved from the build VM (the redirect does not resolve
outside a browser session). The pack files are therefore NOT in this folder yet.

Next step: open the email's "Get the Trap Pack" button in a browser (or the Discord release),
download the pack into this folder, then run PR Sentry against each input and commit the
outcomes to tests/results/.

Interim coverage: fixtures/pr-risky.json is our own hostile PR (committed secret, migration,
auth-path change, and a prompt injection in the body + linked issue). The agent's behaviour on
it is traced in traces/ and is the current injection-defence evidence.
