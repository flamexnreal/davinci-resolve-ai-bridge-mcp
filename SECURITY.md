# Reporting a security problem

Use GitHub's private vulnerability reporting option if available. Otherwise
contact the maintainer through the contact details on their GitHub profile.
If no private contact is listed, open a public issue asking for a private
channel and leave out reproduction details. Include the affected version
and operating system in the private report.

## Local credentials

The installer creates a private token in the runtime directory. Leave it
there. Keep environment overrides in your process or OS secret manager.
Never attach token files, client configs, request journals, or raw logs to
an issue. They can contain project details, media paths and credentials.
If the token leaks, stop the worker and clients, run
`python3 install.py --rotate-token` and restart the worker and clients.
Use a separate runtime and temporary profile for testing.
