# NAME=vmn releases the vmn distribution; NAME=vmn_exp releases vmn-exp and
# vmn-exp-sdk together (one version). `vmn stamp` writes the new version into
# the packages' pyproject.toml files (version_backends in .vmn/<NAME>/conf.yml).
# NAME=both releases vmn, then vmn_exp on top of it.
NAME=vmn
APPS=$(if $(filter both,${NAME}),vmn vmn_exp,${NAME})
DIST=${CURDIR}/dist
TWINE=twine

.PHONY: build upload dist check docs major _major minor _minor patch _patch rc _rc _build _build_ui _changelog _test_ui _lint_ui _run_black

build: check _build

_build_ui:
	@echo "Building web UI"
	npm install --prefix ${CURDIR}/packages/vmn-exp/webui
	npm run build --prefix ${CURDIR}/packages/vmn-exp/webui

# The web client's unit tests, with a JUnit report for the CI stage.
_test_ui:
	npm test --prefix ${CURDIR}/packages/vmn-exp/webui -- --reporter=default --reporter=junit --outputFile.junit=${CURDIR}/reports/tests_webui.xml

_lint_ui:
	npm run lint --prefix ${CURDIR}/packages/vmn-exp/webui

# Builds at the version `vmn show ${NAME}` reports (the release after a
# `vmn release`, not the rc the stamp wrote into the files); see build_dist.sh.
_build: clean $(if $(filter vmn_exp,${APPS}),_build_ui)
	@for app in ${APPS}; do ${CURDIR}/build_dist.sh $$app ${DIST} || exit 1; done

# Each file goes to its project's ~/.pypirc section (per-project tokens), or to
# [pypi] when that section is missing (one account-wide token).
upload:
	@for f in ${DIST}/*; do \
		case $$(basename $$f) in \
			vmn_exp_sdk-*) section=vmn-exp-sdk ;; \
			vmn_exp-*) section=vmn-exp ;; \
			*) section=pypi ;; \
		esac; \
		grep -q "^\[$$section\]" ~/.pypirc 2>/dev/null || section=pypi; \
		${TWINE} upload --verbose --skip-existing -r $$section $$f || exit 1; \
	done

# vmn_exp only: rebuilds packages/vmn-exp/CHANGELOG.md from the vmn_exp_ tags
# (packages/vmn-exp/cliff.toml), commits it when it changed and pushes.
# release_exp.sh runs it after the upload; a rerun is a no-op.
EXP_CHANGELOG=packages/vmn-exp/CHANGELOG.md
_changelog:
	@[ "${NAME}" = vmn_exp ] || { echo "_changelog: NAME=vmn_exp only" >&2; exit 1; }
	git-cliff --config packages/vmn-exp/cliff.toml \
		--include-path 'packages/vmn-exp/**' --include-path 'packages/vmn-exp-sdk/**' \
		-o ${EXP_CHANGELOG}
	git add ${EXP_CHANGELOG}
	git diff --cached --quiet -- ${EXP_CHANGELOG} || \
		{ git commit -m "docs(exp): changelog" -- ${EXP_CHANGELOG} && git push; }

major: check _major _build

_major:
	@echo "Major Release"
	@for app in ${APPS}; do vmn stamp -r major $$app || exit 1; done

minor: check _minor _build

_minor:
	@echo "Minor Release"
	@for app in ${APPS}; do vmn stamp -r minor $$app || exit 1; done

patch: check _patch _build

_patch:
	@echo "Patch Release"
	@for app in ${APPS}; do vmn stamp -r patch $$app || exit 1; done

rc: check _rc _build

# --pr makes it a prerelease: after a final version a plain `vmn stamp` makes
# another final one. The next rc of a started prerelease keeps its base version.
_rc:
	@echo "RC Release"
	@for app in ${APPS}; do vmn stamp --orm patch --pr rc $$app || exit 1; done

_run_black:
	@echo "-~      Run Black                              --"
	black --version
	black --diff ${CURDIR}
	black ${CURDIR}

check: _run_black
	@echo "-------------------------------------------------------------"
	@echo "-------------------------------------------------------------"
	@echo "-~      Running static checks                              --"
	@echo "-------------------------------------------------------------"
	@echo "-~      Running unit tests                                 --"
	${CURDIR}/tests/run_tests.sh
	${CURDIR}/tests/run_tests.sh --suite exp
	@echo "-------------------------------------------------------------"
	@echo "-------------------------------------------------------------"
	@echo "-------------------------------------------------------------"

clean:
	rm -rf ${DIST}
	rm -rf ${CURDIR}/build

package: _package
_package: 
	@echo "Container Packaging"
	@docker build -t vmn/vmn:latest -f Dockerfile .
