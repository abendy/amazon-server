# Storing an access key safely

`aws configure --profile <name>` echoes both key values into the terminal, so they land in
scrollback and any multiplexer history. Passing a value on the command line
(`aws configure set aws_secret_access_key <SECRET>`) is no better: it lands in shell history.

Paste this block instead, in zsh or bash. It asks for the profile name, then the key ID and the
secret without showing them, stores both in the profile, and prints the profile's IAM user:

```bash
(
  printf 'Profile name: '; read -r profile
  printf 'Access key ID: '; read -rs key_id; echo
  printf 'Secret access key: '; read -rs secret; echo
  aws configure set aws_access_key_id "$key_id" --profile "$profile" &&
  aws configure set aws_secret_access_key "$secret" --profile "$profile" &&
  aws sts get-caller-identity --profile "$profile" --query Arn --output text
)
```

- History keeps only the block, never the values: they are typed at the prompts, not in a
  command.
- The parentheses run it in a subshell, so the variables are gone when it ends.
- The last line proves the key works. A wrong key prints `InvalidClientTokenId`; paste the
  block again.

If the interactive form was already used, clear the pane history afterwards (for example
`tmux clear-history -t <session>`), and rotate the key if the screen was shared.
