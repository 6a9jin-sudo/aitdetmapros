document.addEventListener('DOMContentLoaded', function () {


    /* =================================
       1. PASSWORD SHOW / HIDE
    ================================= */

    const toggleButtons = document.querySelectorAll(
        '.toggle-password'
    );


    toggleButtons.forEach(function (button) {

        button.addEventListener('click', function () {

            const targetId = this.dataset.target;

            const input = document.getElementById(targetId);

            if (!input) return;


            if (input.type === 'password') {

                input.type = 'text';

                this.textContent = '🙈';

                this.setAttribute(
                    'aria-label',
                    'Hide password'
                );

            } else {

                input.type = 'password';

                this.textContent = '👁';

                this.setAttribute(
                    'aria-label',
                    'Show password'
                );

            }

        });

    });



    /* =================================
       2. CONFIRM PASSWORD
    ================================= */

    const password =
        document.getElementById('id_password') ||
        document.getElementById('id_password1');

    const confirmPassword =
        document.getElementById('id_confirm_password') ||
        document.getElementById('id_password2');

    const matchMessage = document.getElementById(
        'password-match'
    );


    function checkPasswordMatch() {

        if (!password || !confirmPassword || !matchMessage) {
            return;
        }


        if (!confirmPassword.value) {

            matchMessage.textContent = '';

            return;

        }


        if (password.value === confirmPassword.value) {

            matchMessage.textContent = '✓ Passwords match';

            matchMessage.style.color = '#8BFFC0';

        } else {

            matchMessage.textContent = '✕ Passwords do not match';

            matchMessage.style.color = '#FF91AA';

        }

    }


    if (password && confirmPassword) {

        password.addEventListener(
            'input',
            checkPasswordMatch
        );

        confirmPassword.addEventListener(
            'input',
            checkPasswordMatch
        );

    }



    /* =================================
       3. FLOATING BUBBLES
    ================================= */

    const prefersReducedMotion = window.matchMedia(
        '(prefers-reduced-motion: reduce)'
    ).matches;


    if (!prefersReducedMotion) {

        const bubbleSizes = [35, 55, 75, 95];

        const bubblePositions = [
            [12, 18],
            [85, 20],
            [72, 80],
            [20, 75],
            [92, 55],
            [45, 12]
        ];


        bubblePositions.forEach(function (position, index) {

            const bubble = document.createElement('div');

            bubble.classList.add('bubble');


            const size = bubbleSizes[
                index % bubbleSizes.length
            ];


            bubble.style.width = size + 'px';

            bubble.style.height = size + 'px';

            bubble.style.left = position[0] + '%';

            bubble.style.top = position[1] + '%';

            bubble.style.animationDelay = (
                index * -1.5
            ) + 's';


            document.body.appendChild(bubble);

        });

    }



    /* =================================
       4. PREVENT DOUBLE FORM SUBMISSION
    ================================= */

    document.querySelectorAll('form').forEach(function (form) {

        form.addEventListener('submit', function (event) {

            const submitButton = form.querySelector(
                'button[type="submit"]'
            );

            if (submitButton) {
                queueMicrotask(function () {
                    if (event.defaultPrevented) {
                        return;
                    }

                    submitButton.dataset.originalText =
                        submitButton.textContent;

                    submitButton.disabled = true;

                    submitButton.textContent = 'Please wait...';
                });
            }

        });

    });


});