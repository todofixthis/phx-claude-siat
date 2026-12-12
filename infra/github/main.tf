# This repo's own GitHub settings, provisioned by the todofixthis module
# (ADR 040). Change them only here, never in the UI or through gh
terraform {
  required_version = ">= 1.9"

  required_providers {
    github = {
      source  = "integrations/github"
      version = "~> 6.0"
    }
  }
}

provider "github" {
  owner = "todofixthis"
}

module "repository" {
  source = "github.com/todofixthis/terraform-github-repository?ref=v1.3.0"

  description = "Plugin for my user-level skills and other Claude-related stuffs"
  # phx-claude-siat-releaser, which pushes the release back-merge from
  # .github/workflows/release.yml. Removing it breaks every release's last step
  develop_bypass_app_ids = [4451198]
  name                   = "phx-claude-siat"
}
