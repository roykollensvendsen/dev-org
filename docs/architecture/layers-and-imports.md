# Layers and imports

<!-- Written by `uv run python scripts/layer_diagram.py`; do not edit by hand. -->

Made from commit 22bd2ffac on 2026-12-25.

Each box is a layer of the quality profile, lowest rank at the bottom, holding its top-level
packages. An arrow is the imports from one package to another, with their count.
A dotted red arrow holds an import that breaks the allowed paths between layers or the
stable-dependencies rule.

Rule-breaking edges: 42 of 225 package edges (158 module pairs break a rule).

```mermaid
flowchart BT
  subgraph r0["Layer 0: state, support"]
    subgraph l_state["state"]
      n_state_backlog["backlog"]
      n_state_state["state"]
    end
    subgraph l_support["support"]
      n_support___init__["__init__"]
      n_support__version["_version"]
      n_support_access_levels["access_levels"]
      n_support_git_run["git_run"]
      n_support_graph["graph"]
      n_support_hub_init["hub_init"]
      n_support_hub_repo["hub_repo"]
      n_support_identity["identity"]
      n_support_issued_tokens["issued_tokens"]
      n_support_knowledge["knowledge"]
      n_support_profile["profile"]
      n_support_redaction["redaction"]
      n_support_text_fit["text_fit"]
    end
  end
  subgraph r1["Layer 1: core-common, policy"]
    subgraph l_core_common["core-common"]
      n_core_common_core["core"]
    end
    subgraph l_policy["policy"]
      n_policy_policy["policy"]
    end
  end
  subgraph r2["Layer 2: agents, gateway, machines"]
    subgraph l_agents["agents"]
      n_agents_agents["agents"]
    end
    subgraph l_gateway["gateway"]
      n_gateway_gateway["gateway"]
    end
    subgraph l_machines["machines"]
      n_machines_providers["providers"]
      n_machines_runtime["runtime"]
    end
  end
  subgraph r3["Layer 3: core"]
    subgraph l_core["core"]
      n_core_core["core"]
    end
  end
  subgraph r4["Layer 4: service"]
    subgraph l_service["service"]
      n_service_attempt_time["attempt_time"]
      n_service_attempts["attempts"]
      n_service_board_wiring["board_wiring"]
      n_service_checkout_staleness["checkout_staleness"]
      n_service_cli_errors["cli_errors"]
      n_service_delivery_work_wiring["delivery_work_wiring"]
      n_service_engine_choice["engine_choice"]
      n_service_engine_facts["engine_facts"]
      n_service_follow["follow"]
      n_service_gh_auth["gh_auth"]
      n_service_host_choice["host_choice"]
      n_service_hub_facts["hub_facts"]
      n_service_hub_log["hub_log"]
      n_service_hub_store["hub_store"]
      n_service_look_wiring["look_wiring"]
      n_service_loop_control["loop_control"]
      n_service_loop_wiring["loop_wiring"]
      n_service_machines_choice["machines_choice"]
      n_service_quality_backfill["quality_backfill"]
      n_service_quality_reading["quality_reading"]
      n_service_reconcilers["reconcilers"]
      n_service_scenario_wiring["scenario_wiring"]
      n_service_service["service"]
      n_service_session_history_wiring["session_history_wiring"]
      n_service_settings["settings"]
      n_service_sinks["sinks"]
      n_service_steer["steer"]
      n_service_workspace_wiring["workspace_wiring"]
    end
  end
  subgraph r5["Layer 5: api, commands, tui, voice"]
    subgraph l_api["api"]
      n_api_mcp["mcp"]
      n_api_rest["rest"]
    end
    subgraph l_commands["commands"]
      n_commands_cli["cli"]
      n_commands_cli_shell["cli_shell"]
      n_commands_cli_view["cli_view"]
      n_commands_commands["commands"]
      n_commands_completion["completion"]
      n_commands_quality_refresh["quality_refresh"]
    end
    subgraph l_tui["tui"]
      n_tui_tui["tui"]
    end
    subgraph l_voice["voice"]
      n_voice_voice["voice"]
    end
  end
  n_agents_agents -.->|80| n_core_common_core
  n_agents_agents -.->|9| n_machines_providers
  n_agents_agents -->|7| n_state_state
  n_agents_agents -->|2| n_support_redaction
  n_api_mcp -->|1| n_policy_policy
  n_api_mcp -->|1| n_service_service
  n_api_mcp -->|2| n_support_access_levels
  n_api_mcp -->|4| n_support_identity
  n_api_rest -.->|2| n_core_core
  n_api_rest -->|2| n_service_service
  n_api_rest -->|3| n_support_identity
  n_api_rest -->|1| n_support_issued_tokens
  n_commands_cli -->|1| n_commands_cli_shell
  n_commands_cli -->|64| n_commands_commands
  n_commands_cli -->|3| n_commands_completion
  n_commands_cli -->|1| n_service_service
  n_commands_cli -->|1| n_support__version
  n_commands_cli_shell -->|1| n_commands_cli_view
  n_commands_cli_shell -->|1| n_core_common_core
  n_commands_cli_shell -->|1| n_service_cli_errors
  n_commands_cli_view -->|14| n_support_text_fit
  n_commands_commands -.->|2| n_api_rest
  n_commands_commands -->|79| n_commands_cli_shell
  n_commands_commands -->|20| n_commands_cli_view
  n_commands_commands -->|1| n_commands_completion
  n_commands_commands -.->|1| n_commands_quality_refresh
  n_commands_commands -.->|203| n_core_core
  n_commands_commands -->|11| n_core_common_core
  n_commands_commands -->|1| n_policy_policy
  n_commands_commands -.->|18| n_service_attempts
  n_commands_commands -->|13| n_service_board_wiring
  n_commands_commands -->|4| n_service_checkout_staleness
  n_commands_commands -->|16| n_service_cli_errors
  n_commands_commands -->|1| n_service_delivery_work_wiring
  n_commands_commands -->|1| n_service_engine_choice
  n_commands_commands -->|6| n_service_engine_facts
  n_commands_commands -->|9| n_service_follow
  n_commands_commands -->|5| n_service_gh_auth
  n_commands_commands -->|1| n_service_host_choice
  n_commands_commands -->|2| n_service_hub_facts
  n_commands_commands -->|1| n_service_hub_log
  n_commands_commands -.->|1| n_service_hub_store
  n_commands_commands -->|3| n_service_look_wiring
  n_commands_commands -->|19| n_service_loop_control
  n_commands_commands -.->|23| n_service_loop_wiring
  n_commands_commands -->|3| n_service_machines_choice
  n_commands_commands -.->|1| n_service_quality_backfill
  n_commands_commands -->|3| n_service_quality_reading
  n_commands_commands -->|2| n_service_scenario_wiring
  n_commands_commands -.->|16| n_service_service
  n_commands_commands -->|4| n_service_session_history_wiring
  n_commands_commands -->|16| n_service_settings
  n_commands_commands -->|5| n_service_sinks
  n_commands_commands -->|3| n_service_steer
  n_commands_commands -->|3| n_service_workspace_wiring
  n_commands_commands -->|1| n_state_backlog
  n_commands_commands -->|29| n_state_state
  n_commands_commands -->|2| n_support_git_run
  n_commands_commands -->|1| n_support_hub_init
  n_commands_commands -->|10| n_support_hub_repo
  n_commands_commands -->|2| n_support_identity
  n_commands_commands -->|1| n_support_issued_tokens
  n_commands_commands -->|2| n_support_knowledge
  n_commands_commands -->|8| n_support_profile
  n_commands_commands -->|1| n_support_redaction
  n_commands_commands -.->|3| n_tui_tui
  n_commands_completion -->|1| n_support_hub_repo
  n_commands_quality_refresh -->|3| n_commands_commands
  n_commands_quality_refresh -.->|3| n_core_core
  n_commands_quality_refresh -->|1| n_state_state
  n_core_core -.->|303| n_core_common_core
  n_core_core -->|7| n_policy_policy
  n_core_core -->|45| n_state_state
  n_core_core -->|4| n_support_identity
  n_core_core -->|4| n_support_knowledge
  n_core_common_core -->|10| n_state_state
  n_core_common_core -->|1| n_support_graph
  n_gateway_gateway -->|59| n_core_common_core
  n_gateway_gateway -->|3| n_policy_policy
  n_gateway_gateway -->|3| n_state_state
  n_machines_providers -->|4| n_core_common_core
  n_machines_providers -->|1| n_state_state
  n_machines_runtime -->|14| n_core_common_core
  n_service_attempt_time -->|4| n_core_core
  n_service_attempt_time -->|1| n_service_follow
  n_service_attempts -->|12| n_agents_agents
  n_service_attempts -.->|7| n_core_core
  n_service_attempts -->|10| n_core_common_core
  n_service_attempts -->|21| n_machines_providers
  n_service_attempts -->|1| n_machines_runtime
  n_service_attempts -.->|1| n_service_attempt_time
  n_service_attempts -->|1| n_service_cli_errors
  n_service_attempts -->|1| n_service_engine_facts
  n_service_attempts -->|1| n_service_gh_auth
  n_service_attempts -->|1| n_service_hub_facts
  n_service_attempts -->|3| n_service_settings
  n_service_attempts -->|3| n_service_sinks
  n_service_attempts -->|5| n_state_state
  n_service_attempts -->|1| n_support_profile
  n_service_board_wiring -.->|9| n_gateway_gateway
  n_service_board_wiring -->|1| n_service_gh_auth
  n_service_board_wiring -->|1| n_service_settings
  n_service_board_wiring -->|1| n_support_git_run
  n_service_checkout_staleness -->|1| n_core_common_core
  n_service_checkout_staleness -->|1| n_service_settings
  n_service_delivery_work_wiring -->|2| n_core_core
  n_service_delivery_work_wiring -->|1| n_core_common_core
  n_service_delivery_work_wiring -->|1| n_gateway_gateway
  n_service_delivery_work_wiring -->|1| n_service_settings
  n_service_engine_choice -.->|1| n_agents_agents
  n_service_engine_facts -.->|16| n_agents_agents
  n_service_engine_facts -.->|4| n_service_follow
  n_service_follow -->|11| n_core_core
  n_service_follow -->|3| n_core_common_core
  n_service_follow -->|2| n_service_gh_auth
  n_service_follow -->|1| n_service_settings
  n_service_follow -->|8| n_state_state
  n_service_follow -->|2| n_support_hub_repo
  n_service_follow -->|2| n_support_profile
  n_service_follow -->|2| n_support_text_fit
  n_service_gh_auth -.->|1| n_gateway_gateway
  n_service_gh_auth -->|1| n_service_settings
  n_service_hub_facts -->|1| n_core_core
  n_service_hub_facts -->|1| n_core_common_core
  n_service_hub_facts -->|1| n_service_settings
  n_service_hub_log -->|2| n_core_core
  n_service_hub_log -->|1| n_state_state
  n_service_hub_store -->|1| n_state_state
  n_service_hub_store -->|3| n_support_profile
  n_service_look_wiring -->|1| n_core_common_core
  n_service_look_wiring -.->|7| n_gateway_gateway
  n_service_look_wiring -.->|5| n_service_attempts
  n_service_look_wiring -->|1| n_service_loop_control
  n_service_loop_control -.->|4| n_core_core
  n_service_loop_control -.->|3| n_gateway_gateway
  n_service_loop_control -->|6| n_machines_runtime
  n_service_loop_control -->|1| n_service_board_wiring
  n_service_loop_control -->|1| n_service_cli_errors
  n_service_loop_control -.->|1| n_service_delivery_work_wiring
  n_service_loop_control -->|1| n_service_hub_facts
  n_service_loop_control -->|3| n_service_settings
  n_service_loop_control -.->|1| n_service_workspace_wiring
  n_service_loop_control -->|4| n_state_state
  n_service_loop_wiring -->|3| n_agents_agents
  n_service_loop_wiring -->|96| n_core_core
  n_service_loop_wiring -->|16| n_core_common_core
  n_service_loop_wiring -->|19| n_gateway_gateway
  n_service_loop_wiring -->|2| n_service_follow
  n_service_loop_wiring -->|2| n_service_loop_control
  n_service_loop_wiring -->|7| n_service_reconcilers
  n_service_loop_wiring -->|4| n_service_settings
  n_service_loop_wiring -->|4| n_service_sinks
  n_service_loop_wiring -->|1| n_service_workspace_wiring
  n_service_loop_wiring -->|1| n_state_backlog
  n_service_loop_wiring -->|2| n_support_git_run
  n_service_loop_wiring -->|1| n_support_hub_repo
  n_service_machines_choice -->|2| n_agents_agents
  n_service_machines_choice -->|5| n_machines_providers
  n_service_machines_choice -->|4| n_machines_runtime
  n_service_machines_choice -->|2| n_service_attempts
  n_service_quality_backfill -->|2| n_core_core
  n_service_quality_backfill -->|1| n_state_state
  n_service_quality_reading -.->|7| n_agents_agents
  n_service_quality_reading -->|2| n_core_core
  n_service_quality_reading -->|1| n_core_common_core
  n_service_reconcilers -->|2| n_core_core
  n_service_reconcilers -->|1| n_core_common_core
  n_service_scenario_wiring -->|2| n_gateway_gateway
  n_service_scenario_wiring -->|1| n_service_follow
  n_service_scenario_wiring -->|1| n_service_gh_auth
  n_service_scenario_wiring -->|1| n_service_settings
  n_service_service -.->|27| n_core_core
  n_service_service -->|8| n_core_common_core
  n_service_service -.->|2| n_service_attempts
  n_service_service -->|1| n_service_board_wiring
  n_service_service -->|5| n_service_follow
  n_service_service -->|1| n_service_hub_store
  n_service_service -->|1| n_service_look_wiring
  n_service_service -->|2| n_service_loop_control
  n_service_service -.->|3| n_service_loop_wiring
  n_service_service -->|3| n_service_settings
  n_service_service -->|2| n_service_sinks
  n_service_service -->|6| n_state_state
  n_service_service -->|1| n_support_identity
  n_service_service -->|2| n_support_knowledge
  n_service_service -->|3| n_support_profile
  n_service_session_history_wiring -.->|7| n_agents_agents
  n_service_settings -.->|3| n_core_core
  n_service_settings -->|1| n_state_state
  n_service_sinks -->|5| n_core_core
  n_service_sinks -.->|1| n_service_follow
  n_service_sinks -.->|1| n_service_hub_log
  n_service_sinks -->|1| n_service_hub_store
  n_service_sinks -->|2| n_service_settings
  n_service_sinks -->|6| n_state_state
  n_service_steer -->|2| n_agents_agents
  n_service_steer -->|1| n_service_cli_errors
  n_service_steer -->|1| n_service_follow
  n_service_steer -->|1| n_service_hub_store
  n_service_steer -->|1| n_state_state
  n_service_steer -->|2| n_support_access_levels
  n_service_steer -->|3| n_support_identity
  n_service_steer -->|1| n_support_issued_tokens
  n_service_workspace_wiring -.->|1| n_core_core
  n_service_workspace_wiring -->|2| n_core_common_core
  n_service_workspace_wiring -.->|4| n_gateway_gateway
  n_service_workspace_wiring -->|1| n_service_gh_auth
  n_service_workspace_wiring -->|1| n_support_hub_repo
  n_state_backlog -->|2| n_state_state
  n_support_hub_repo -->|1| n_state_state
  n_support_identity -->|1| n_state_state
  n_support_issued_tokens -->|1| n_state_state
  n_support_knowledge -->|1| n_state_state
  n_support_profile -->|1| n_state_state
  n_support_profile -.->|1| n_support_issued_tokens
  n_tui_tui -.->|1| n_commands_cli_shell
  n_tui_tui -.->|2| n_commands_cli_view
  n_tui_tui -.->|4| n_commands_commands
  n_tui_tui -.->|8| n_core_core
  n_tui_tui -->|1| n_core_common_core
  n_tui_tui -->|8| n_service_follow
  n_tui_tui -->|2| n_service_settings
  n_tui_tui -->|1| n_state_state
  n_voice_voice -->|1| n_state_state
  n_voice_voice -->|1| n_support_identity
  linkStyle 0,1,8,21,25,26,29,41,44,46,49,65,68,70,86,90,99,109,110,111,120,130,131,133,134,138,141,162,171,173,179,186,187,190,191,203,205,214,215,216,217,218 stroke:#d33,stroke-width:2px
```
