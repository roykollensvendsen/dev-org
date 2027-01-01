# Contract `folder-seams`, version 1

Provided by `dev_org.adapters.gateway` (MOD-R9). Form: names of settings.

A test can stand a folder in for the outside world (GEN-R44). Three
environment settings say where, and the gateway owns their names:

- `dev_org.adapters.gateway.board_dir.BOARD_DIR_ENV`: the folder that holds the
  board.
- `dev_org.adapters.gateway.engine_script.SCRIPT_ENV`: the script that plays the
  engine.
- `dev_org.adapters.gateway.github_dir.GITHUB_DIR_ENV`: the folder that stands
  in for
  GitHub.

Each is a plain string, the name of an environment variable. The code that
starts the loop reads them to choose between the folders and the real board
(issue #3023). How a folder is read and written is no part of this contract.

A consumer names it as `dev_org.adapters.gateway:folder-seams@1`. A change that
breaks a
consumer raises the major version and is a manager's issue (MOD-R3).
