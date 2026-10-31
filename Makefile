PYTHON ?= python3
BB_RUNTIMES ?= $(HOME)/work/toolchain/bb-smp
EXPLORER_ARGS ?=

.PHONY: run

run:
	PYTHONPATH="$(CURDIR):$(BB_RUNTIMES)/support/rts_prebuilder_project:$(BB_RUNTIMES)/support/bb_runtimes_targets_gen$${PYTHONPATH:+:$$PYTHONPATH}" \
	    $(PYTHON) -m component_explorer --bb-runtimes "$(BB_RUNTIMES)" $(EXPLORER_ARGS)
