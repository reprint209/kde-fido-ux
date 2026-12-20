# Included by the upstream project only in the lab build.
function(add_dialog_test)
    find_package(Qt6 REQUIRED COMPONENTS Test)
    get_target_property(agent_libraries polkit-kde-authentication-agent-1 LINK_LIBRARIES)
    add_executable(dialog-test
        "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/dialog-test.cpp"
        QuickAuthDialog.cpp QuickAuthDialog.qrc IdentitiesModel.cpp
    )
    target_include_directories(dialog-test PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
    target_link_libraries(dialog-test PRIVATE ${agent_libraries} Qt6::Test)
endfunction()

cmake_language(DEFER CALL add_dialog_test)
