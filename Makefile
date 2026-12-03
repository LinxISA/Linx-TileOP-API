LIBNAME = tileop-api
VERSION = 0.59.0
HEADERS = $(wildcard include/*.h) $(wildcard include/*.hpp) include/jcore include/cpu_sim include/aarch64 include/common
TILEOP_API_REVISION ?= $(shell git rev-parse HEAD 2>/dev/null || printf unknown)
TILEOP_API_REVISION_IS_EXACT ?= $(shell test -z "$$(git status --porcelain --untracked-files=all 2>/dev/null)" && printf 1 || printf 0)


# install to system include directory of Clang
CLANG_PREFIX ?=
INSTALL_DIR = $(shell $(CLANG_PREFIX)/bin/clang -print-resource-dir)/include/$(LIBNAME)

.PHONY: check check-sync-proposal install uninstall

check: check-sync-proposal
	python3 tools/generate_engine_docs.py --check
	python3 tools/check_issue_49_docs.py
	python3 tools/check_issue_269_docs.py
	python3 tools/check_tileop_usage_examples.py
	python3 tools/check_no_legacy_tileop_api.py
	python3 tools/check_pto_catalog_alignment.py
	python3 test/test_packed_global_stride.py
	python3 test/test_mx_local_scale_contract.py
	python3 test/test_issue312_bias_macro.py
	python3 test/test_issue314_row_expand_offset.py
	python3 test/test_f32_norm_element_view_api.py
	python3 test/test_v058_engine_contract.py
	python3 test/test_pto0585_layout_interfaces.py
	python3 test/test_issue_272_276_contract.py
	python3 test/test_issue_398_399_contract.py
	python3 test/test_shared_nd_to_cube.py
	python3 test/test_local_m32_tload_assembly.py
	python3 test/test_tpack_element_assembly_api.py
	python3 test/test_pr_gate_cache_order.py
	python3 test/test_macro_coverage.py
	python3 test/test_pto059_gap_api.py
	python3 test/test_pto_main_contract.py
	python3 test/test_tsel_contract.py
	python3 test/test_tcvt_select_regressions.py
	python3 test/test_static_matmul_shapes.py
	python3 test/test_predicate_adapters.py
	python3 test/test_indexed_tlsu_range.py
	python3 test/test_scalar_cvt.py
	python3 test/test_scalar_shareability.py
	python3 test/test_packed_bits.py
	python3 test/test_packed_bf16_numeric.py
	python3 test/test_issue325_legacy_simt.py
	python3 test/test_version_header.py
	python3 test/test_layout_header_link.py
	python3 test/test_element_tile_api.py
	python3 test/test_tile_array_participant_mask.py
	python3 test/test_tile_carrier_boundary_transport.py
	python3 test/test_i64_element_tile_api.py
	python3 test/test_i64_element_tile_runtime.py
	python3 test/test_integer_element_storage.py
	python3 test/test_dense_f16_element_tile_api.py
	python3 test/test_hierarchical_element_storage_api.py
	python3 test/test_runtime_adapter_contract.py
	$(CXX) -std=c++20 -D__linx -include test/linx_host_type_shim.hpp \
		-fsyntax-only -Iinclude test/ptoas_linx_type_compat.cpp
	$(CXX) -std=c++20 -D__linx -include test/linx_host_type_shim.hpp \
		-fsyntax-only -Iinclude test/pto0583_contract.cpp
	bash -n test/tileop_api/compile.all test/tileop_api/run_negatives.sh \
		test/tileop_api/verify_pto0583_asm.sh \
		test/tileop_api/verify_target_cxx_frontend.sh
	@if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then \
		git diff --check; \
	fi

check-sync-proposal:
	python3 test/test_sync_intrinsics_proposal.py -v

install:
	@echo "Installing $(LIBNAME) to Clang toolchain at $(INSTALL_DIR)"
	@mkdir -p $(INSTALL_DIR)
	@cp -r $(HEADERS) $(INSTALL_DIR)
	@{ \
		echo '#ifndef PTO_TILEOP_API_REVISION_HPP'; \
		echo '#define PTO_TILEOP_API_REVISION_HPP'; \
		echo ''; \
		echo '#define PTO_TILEOP_API_VERSION "$(VERSION)"'; \
		echo '#define PTO_TILEOP_API_SPEC_VERSION "0.59.0"'; \
		echo '#define PTO_TILEOP_API_REVISION "$(TILEOP_API_REVISION)"'; \
		echo '#define PTO_TILEOP_API_REVISION_IS_EXACT $(TILEOP_API_REVISION_IS_EXACT)'; \
		echo ''; \
		echo '#define PTO_TILEOP_API_HAS_LOCAL_M32_TLOAD_ASSEMBLY 1'; \
		echo '#define PTO_TILEOP_API_HAS_SHARED_ND_TO_CUBE 1'; \
		echo '#define PTO_TILEOP_API_HAS_LOCAL_B_KN_FIX 1'; \
		echo '#define PTO_TILEOP_API_HAS_TEXPDIF 1'; \
		echo '#define PTO_TILEOP_API_HAS_ELEMENT_TILE 1'; \
		echo '#define PTO_TILEOP_API_HAS_ELEMENT_VIEW_METADATA 1'; \
		echo '#define PTO_TILEOP_API_HAS_TYPED_ELEMENT_VIEWS 1'; \
		echo '#define PTO_TILEOP_API_HAS_SCALAR_SHAREABILITY 1'; \
		echo '#define PTO_TILEOP_API_HAS_LEGACY_SIMT_CONTRACT 1'; \
		echo '#define PTO_TILEOP_API_HAS_BF16X2_BITS 1'; \
		echo '#define PTO_TILEOP_API_HAS_JANUS_PACKED_BF16 1'; \
		echo '#define PTO_TILEOP_API_HAS_SYNC_CORE 1'; \
		echo '#define PTO_TILEOP_API_HAS_GROUP_RUNTIME_ABI 1'; \
		echo '#define PTO_TILEOP_API_HAS_TILE_ARRAY_PARTICIPANT_MASK 1'; \
		echo '#define PTO_TILEOP_API_HAS_512_INTEGER_ELEMENT_TILE 1'; \
		echo '#define PTO_TILEOP_API_HAS_I64_ELEMENT_TILE_LEAF32 1'; \
		echo '#define PTO_TILEOP_API_HAS_DENSE_F16_U16_ELEMENT_TILE 1'; \
		echo '#define PTO_TILEOP_API_HAS_HIERARCHICAL_ELEMENT_STORAGE 1'; \
		echo ''; \
		echo '#define PTO_TILEOP_API_HAS_INDEXED_TLSU_RANGE 1'; \
		echo '#define PTO_TILEOP_API_HAS_TLEA 1'; \
		echo '#define PTO_TILEOP_API_HAS_TCI64 1'; \
		echo '#define PTO_TILEOP_API_HAS_INTEGER_ELEMENT_STORAGE_1024 1'; \
		echo '#define PTO_TILEOP_API_HAS_I32_ELEMENT_STORAGE_2048 1'; \
		echo '#define PTO_TILEOP_API_HAS_NORM_U32_ELEMENT_VIEW_V2 1'; \
		echo '#endif'; \
	} > $(INSTALL_DIR)/common/pto_tileop_api_revision.hpp
	@echo "Installation complete. Now you can use #include <$(LIBNAME)/header.h>"

uninstall:
	@echo "Removing $(INSTALL_DIR)"
	@rm -rf $(INSTALL_DIR)
	@echo "Uninstall complete"
