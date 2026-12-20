#include <security/pam_ext.h>
#include <security/pam_modules.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define STATE "/run/polkit-lab/"

static void record(const char *event)
{
    FILE *file = fopen(STATE "events", "ae");
    if (file) {
        fprintf(file, "%s\n", event);
        fclose(file);
    }
}

static int prompt(pam_handle_t *pamh, const char *event, const char *text, const char *expected)
{
    char *reply = NULL;
    record(event);
    int status = pam_prompt(pamh, PAM_PROMPT_ECHO_OFF, &reply, "%s", text);
    if (status == PAM_SUCCESS && (!reply || strcmp(reply, expected) != 0)) {
        status = PAM_AUTH_ERR;
    }
    if (reply) {
        explicit_bzero(reply, strlen(reply));
        free(reply);
    }
    return status;
}

PAM_EXTERN int pam_sm_authenticate(pam_handle_t *pamh, int flags, int argc, const char **argv)
{
    (void)flags;
    (void)argc;
    (void)argv;
    char mode[32] = "";
    FILE *file = fopen(STATE "mode", "re");
    if (file) {
        if (fscanf(file, "%31s", mode) != 1) {
            mode[0] = '\0';
        }
        fclose(file);
    }
    if (strcmp(mode, "password") == 0) {
        return prompt(pamh, "password", "Password: ", "labpass");
    }
    if (strcmp(mode, "pin-touch") != 0 && strcmp(mode, "fallback") != 0) {
        return PAM_AUTH_ERR;
    }

    int status = prompt(pamh, "pin", "Please enter the PIN: ", "2468");
    if (status != PAM_SUCCESS) {
        return status;
    }
    status = pam_info(pamh, "Please touch the FIDO authenticator.");
    if (status != PAM_SUCCESS) {
        return status;
    }
    record("touch");
    for (int attempt = 0; attempt < 600; attempt++) {
        if (unlink(STATE "advance") == 0) {
            if (strcmp(mode, "fallback") == 0) {
                return prompt(pamh, "password", "Password: ", "labpass");
            }
            return PAM_SUCCESS;
        }
        usleep(100000);
    }
    return PAM_AUTH_ERR;
}

PAM_EXTERN int pam_sm_setcred(pam_handle_t *pamh, int flags, int argc, const char **argv)
{
    (void)pamh;
    (void)flags;
    (void)argc;
    (void)argv;
    return PAM_SUCCESS;
}
