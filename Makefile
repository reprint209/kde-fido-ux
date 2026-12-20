patch := patches/0001-polkit-prompts.patch
bash_scripts := scripts/kde-source.sh ui/build-and-test.sh token/build.sh guest/fixture/check \
	guest/fixture/input guest/fixture/install guest/fixture/mkinitcpio.conf \
	guest/fixture/ready guest/fixture/scenario
python_scripts := guest/lab.py guest/smoke.py guest/negative.py \
	token/guest-smoke.py token/polkit-smoke.py

.PHONY: fetch-upstream check review apply

fetch-upstream:
	@bash scripts/kde-source.sh fetch

check:
	@source_dir=$$(bash scripts/kde-source.sh path) || exit 1; \
	git --no-optional-locks -C "$$source_dir" apply --check --index "$(abspath $(patch))"
	@for script in $(bash_scripts); do bash -n "$$script" || exit 1; done
	@sh -n guest/fixture/events
	@for script in $(python_scripts); do \
		python3 -B -c 'import sys; from pathlib import Path; compile(Path(sys.argv[1]).read_bytes(), sys.argv[1], "exec")' "$$script" || exit 1; \
	done
	@python3 -B -m unittest discover -s token

review: check
	@git apply --stat --summary "$(patch)"
	@printf '\nInspect the patch: %s\n' "$(patch)"
	@printf '%s\n' \
		'Compare stock and candidate dialogs: ui/build-and-test.sh compare (see ui/README.md).' \
		'Check guest authorization and fallback: see guest/README.md.' \
		'Check authorization with a simulated FIDO2 PIN and touch: see token/README.md.'

apply:
	@printf 'make apply is disabled; see README.md for isolated lab tests.\n' >&2
	@exit 1
