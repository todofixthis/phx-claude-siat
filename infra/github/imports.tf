# Adoption only: remove this file once the maintainer confirms the first apply
# has run, or on any PR whose plan fails on one of these addresses
import {
  id = "phx-claude-siat"
  to = module.repository.github_branch_default.this
}

import {
  id = "phx-claude-siat"
  to = module.repository.github_repository.this
}

import {
  id = "phx-claude-siat"
  to = module.repository.github_repository_dependabot_security_updates.this
}

import {
  id = "phx-claude-siat:19925914"
  to = module.repository.github_repository_ruleset.tags_release[0]
}

import {
  id = "phx-claude-siat:19018836"
  to = module.repository.github_repository_ruleset.trunk["develop"]
}

import {
  id = "phx-claude-siat:19925877"
  to = module.repository.github_repository_ruleset.trunk["main"]
}

import {
  id = "phx-claude-siat"
  to = module.repository.github_repository_vulnerability_alerts.this
}
