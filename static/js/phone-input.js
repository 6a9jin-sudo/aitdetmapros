document.addEventListener("DOMContentLoaded", function () {

    const phoneInput = document.querySelector("#id_phone");

    if (!phoneInput) {
        return;
    }

    const form = phoneInput.closest("form");

    if (!form) {
        return;
    }

    const formValidationMessage = form.querySelector(
        ".registration-validation-message"
    );
    const submitButton = form.querySelector('button[type="submit"]');

    function restoreSubmitButton() {
        if (!submitButton) {
            return;
        }

        submitButton.disabled = false;

        if (submitButton.dataset.originalText) {
            submitButton.textContent = submitButton.dataset.originalText;
        }
    }

    // Create validation message
    const errorMessage = document.createElement("small");

    errorMessage.className = "phone-validation-error";
    errorMessage.setAttribute("aria-live", "polite");

    phoneInput.parentNode.insertAdjacentElement(
        "afterend",
        errorMessage
    );

    // Initialise international telephone input
    const iti = window.intlTelInput(phoneInput, {

        initialCountry: "in",

        separateDialCode: true,

        countrySearch: true,

        formatAsYouType: true,

        strictMode: true,

        nationalMode: false,

        loadUtils: () =>
            import(
                "https://cdn.jsdelivr.net/npm/intl-tel-input@25.3.1/build/js/utils.js"
            )

    });


    // Clear error when user changes number
    phoneInput.addEventListener("input", function () {

        errorMessage.textContent = "";

        phoneInput.classList.remove("phone-invalid");

    });


    // Clear error when country changes
    phoneInput.addEventListener("countrychange", function () {

        errorMessage.textContent = "";

        phoneInput.classList.remove("phone-invalid");

    });

    if (formValidationMessage) {
        form.addEventListener("input", function () {

            formValidationMessage.textContent = "";
            formValidationMessage.hidden = true;

        });

        form.addEventListener("change", function () {

            formValidationMessage.textContent = "";
            formValidationMessage.hidden = true;

        });
    }


    // Validate before submitting
    form.addEventListener("submit", async function (event) {

        event.preventDefault();

        errorMessage.textContent = "";

        phoneInput.classList.remove("phone-invalid");

        if (formValidationMessage) {
            const requiredFields = Array.from(
                form.querySelectorAll(
                    "input[required], select[required], textarea[required]"
                )
            ).filter((field) => field.type !== "hidden");

            const firstMissingField = requiredFields.find(
                (field) => !field.value.trim()
            );

            if (firstMissingField) {
                formValidationMessage.textContent =
                    "Please complete all fields.";
                formValidationMessage.hidden = false;
                firstMissingField.focus();
                restoreSubmitButton();

                return;
            }
        }

        try {

            // Wait until validation utilities load
            await iti.promise;

            if (!phoneInput.value.trim()) {

                errorMessage.textContent =
                    "Please enter your phone number.";

                phoneInput.classList.add("phone-invalid");

                phoneInput.focus();
                restoreSubmitButton();

                return;
            }

            // Validate against selected country's numbering rules
            if (!iti.isValidNumber()) {

                errorMessage.textContent =
                    "Please enter a valid phone number for the selected country.";

                phoneInput.classList.add("phone-invalid");

                phoneInput.focus();
                restoreSubmitButton();

                return;
            }

            // Convert to international E.164 format
            phoneInput.value = iti.getNumber();

            // Submit Django form
            form.submit();

        }

        catch (error) {

            console.error("Phone validation error:", error);

            errorMessage.textContent =
                "Phone validation could not be loaded. Please check your internet connection and try again.";

            restoreSubmitButton();

        }

    });

});