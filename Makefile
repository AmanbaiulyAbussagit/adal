.PHONY: setup test demo mainnet serve

setup:          ## create .venv and install dependencies
	python3 -m venv .venv && .venv/bin/pip install -q -r requirements.lock

test:           ## run the test suite
	.venv/bin/python -m pytest -q

demo:           ## offline demo on a simulated chain: http://127.0.0.1:8000
	.venv/bin/python -m adal demo

mainnet:        ## download zecd and prepare a mainnet watch-only node
	scripts/mainnet-setup.sh

serve:          ## web app against the local zecd (start bin/zecd --conf zecd.toml first)
	ADAL_ZECD_PASSWORD_FILE=rpc.password .venv/bin/python -m adal serve
