# Supabase Self-Hosted Deployment

An **_Ansible role_** facilitates the **_self-hosted Supabase deployment_** process on `KVM-DB02`, providing a database and backend platform for applications.

## 1. Supabase Deployment

- On each run, the role fetches the latest default branch from the official Supabase repository and deploys the upstream Docker Compose stack.
- On the first run, the role copies the upstream `.env.example` file and generates the stack secrets and legacy API keys.
- The `.env` file is stored on `KVM-DB02` with mode `0600` and is not copied into the Ansible repository.
- The dashboard Basic Auth username and password use `ansible_user` and `ansible_password`; protect the Ansible password with Ansible Vault.
- Image pulling follows the `docker_image_pull_action` variable.

## 2. Supabase Access

- By default, the public URL is `https://supabase.{{ domain_name }}`.
- Configure DNS and a reverse proxy or Cloudflare Tunnel to route the hostname to `KVM-DB02` on port `8000`.
- For LAN access by IP address, use `http://<KVM-DB02_IP>:8000` and set `supabase_public_url` and `supabase_site_url` to that URL.
- The `SITE_URL` setting controls the default redirect URL for Supabase Auth.

## 3. Updates & Security

- The role follows the upstream default branch, so each run may apply unreviewed changes; back up the database and review the upstream upgrade guidance before running the playbook.
- Review the upstream Compose port mappings and restrict network access with the host firewall.
