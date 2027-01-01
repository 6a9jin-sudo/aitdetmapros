(() => {
    const startButton = document.querySelector("[data-record-start]");
    const stopButton = document.querySelector("[data-record-stop]");
    const status = document.querySelector("[data-record-status]");
    const audioInput = document.querySelector("#analysis-audio-input");

    if (!startButton || !stopButton || !status || !audioInput) {
        return;
    }

    let recorder;
    let mediaStream;
    let recordedChunks = [];

    function setStatus(message, isRecording = false) {
        status.textContent = message;
        status.classList.toggle("is-recording", isRecording);
    }

    function encodeWav(samples, sampleRate) {
        const buffer = new ArrayBuffer(44 + samples.length * 2);
        const view = new DataView(buffer);
        const writeText = (offset, text) => {
            for (let index = 0; index < text.length; index += 1) {
                view.setUint8(offset + index, text.charCodeAt(index));
            }
        };

        writeText(0, "RIFF");
        view.setUint32(4, 36 + samples.length * 2, true);
        writeText(8, "WAVE");
        writeText(12, "fmt ");
        view.setUint32(16, 16, true);
        view.setUint16(20, 1, true);
        view.setUint16(22, 1, true);
        view.setUint32(24, sampleRate, true);
        view.setUint32(28, sampleRate * 2, true);
        view.setUint16(32, 2, true);
        view.setUint16(34, 16, true);
        writeText(36, "data");
        view.setUint32(40, samples.length * 2, true);

        for (let index = 0; index < samples.length; index += 1) {
            const sample = Math.max(-1, Math.min(1, samples[index]));
            view.setInt16(
                44 + index * 2,
                sample < 0 ? sample * 0x8000 : sample * 0x7fff,
                true,
            );
        }

        return new Blob([buffer], { type: "audio/wav" });
    }

    async function attachWavToForm(session) {
        const recording = new Blob(session.chunks, {
            type: session.recorder.mimeType || "audio/webm",
        });
        if (!recording.size) {
            setStatus("No audio was captured. Please try recording again.");
            return;
        }

        let audioContext;
        try {
            const AudioContextClass = window.AudioContext || window.webkitAudioContext;
            if (!AudioContextClass) {
                throw new Error("Audio conversion is not supported in this browser.");
            }

            audioContext = new AudioContextClass();
            const decoded = await audioContext.decodeAudioData(
                await recording.arrayBuffer(),
            );
            const monoSamples = new Float32Array(decoded.length);

            for (let channel = 0; channel < decoded.numberOfChannels; channel += 1) {
                const channelData = decoded.getChannelData(channel);
                for (let index = 0; index < decoded.length; index += 1) {
                    monoSamples[index] += channelData[index] / decoded.numberOfChannels;
                }
            }

            const wav = encodeWav(monoSamples, decoded.sampleRate);
            const file = new File(
                [wav],
                `machine-recording-${Date.now()}.wav`,
                { type: "audio/wav" },
            );
            const transfer = new DataTransfer();
            transfer.items.add(file);
            audioInput.files = transfer.files;
            audioInput.dispatchEvent(new Event("change", { bubbles: true }));
            setStatus("Recording ready. Submit the form to analyze it.");
        } catch (error) {
            setStatus(
                error instanceof Error
                    ? `${error.message} You can upload an audio file instead.`
                    : "Could not prepare the recording. You can upload an audio file instead.",
            );
        } finally {
            if (audioContext && audioContext.state !== "closed") {
                await audioContext.close();
            }
            if (session.stream) {
                session.stream.getTracks().forEach((track) => track.stop());
            }
            startButton.disabled = false;
        }
    }

    startButton.addEventListener("click", async () => {
        if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
            setStatus("Microphone recording is not supported here. Upload an audio file instead.");
            return;
        }

        try {
            mediaStream = await navigator.mediaDevices.getUserMedia({
                audio: {
                    echoCancellation: true,
                    noiseSuppression: true,
                    autoGainControl: true,
                },
            });
            recordedChunks = [];
            recorder = new MediaRecorder(mediaStream);
            const session = {
                recorder,
                chunks: recordedChunks,
                stream: mediaStream,
            };
            recorder.addEventListener("dataavailable", (event) => {
                if (event.data.size) {
                    session.chunks.push(event.data);
                }
            });
            recorder.addEventListener("stop", () => {
                void attachWavToForm(session);
            }, { once: true });
            recorder.start();
            startButton.disabled = true;
            stopButton.disabled = false;
            setStatus("Recording… capture a few seconds of machine sound, then stop.", true);
        } catch (error) {
            if (mediaStream) {
                mediaStream.getTracks().forEach((track) => track.stop());
                mediaStream = undefined;
            }
            setStatus(
                error instanceof Error
                    ? `${error.message} Check microphone permission or upload a file.`
                    : "Could not access the microphone. Check permission or upload a file.",
            );
        }
    });

    stopButton.addEventListener("click", () => {
        if (recorder && recorder.state !== "inactive") {
            recorder.stop();
        }
        stopButton.disabled = true;
        setStatus("Preparing your recording…");
    });
})();

(() => {
    const form = document.querySelector("[data-analysis-form]");
    const overlay = document.querySelector("[data-analysis-loader]");
    const ring = document.querySelector("[data-analysis-ring]");
    const percentLabel = document.querySelector("[data-analysis-percent]");
    const status = document.querySelector("[data-analysis-status]");
    const feedback = document.querySelector("[data-analysis-feedback]");

    if (!form || !overlay || !ring || !percentLabel || !status || !feedback) {
        return;
    }

    const submitButton = form.querySelector('button[type="submit"]');
    const loadingCard = overlay.querySelector(".machine-loading-card");
    let previousFocus = null;
    let processingTimer;

    if (loadingCard) {
        loadingCard.tabIndex = -1;
    }

    function restoreFocus() {
        if (previousFocus && document.contains(previousFocus)) {
            previousFocus.focus();
        }
        previousFocus = null;
    }

    function showLoader() {
        previousFocus = document.activeElement;
        overlay.hidden = false;
        document.body.classList.add("machine-is-processing");
        if (loadingCard) {
            loadingCard.focus();
        }
    }

    function updateProgress(value) {
        const progress = Math.max(0, Math.min(100, Math.round(value)));
        ring.style.setProperty("--progress", `${progress * 3.6}deg`);
        percentLabel.textContent = `${progress}%`;
        ring.setAttribute("aria-valuenow", String(progress));
    }

    function hideLoader() {
        window.clearInterval(processingTimer);
        overlay.hidden = true;
        document.body.classList.remove("machine-is-processing");
        restoreFocus();
        if (submitButton) {
            submitButton.disabled = false;
        }

        overlay.addEventListener("keydown", (event) => {
            if (event.key === "Tab") {
                event.preventDefault();
                if (loadingCard) loadingCard.focus();
            }
        });
    }

    form.addEventListener("submit", (event) => {
        event.preventDefault();
        feedback.hidden = true;
        feedback.textContent = "";
        showLoader();
        status.textContent = "Uploading your sound recording…";
        updateProgress(0);
        if (submitButton) {
            submitButton.disabled = true;
        }

        const request = new XMLHttpRequest();
        const analysisUrl = form.getAttribute("action") || window.location.href;
        request.open(form.method || "POST", analysisUrl);
        request.setRequestHeader("X-Requested-With", "XMLHttpRequest");
        request.setRequestHeader("Accept", "application/json");

        request.upload.addEventListener("progress", (uploadEvent) => {
            if (uploadEvent.lengthComputable) {
                updateProgress(uploadEvent.loaded / uploadEvent.total * 35);
            }
        });

        request.upload.addEventListener("load", () => {
            status.textContent = "AI is analyzing your machine sound…";
            updateProgress(40);
            processingTimer = window.setInterval(() => {
                const current = Number.parseInt(percentLabel.textContent, 10);
                if (current < 95) {
                    updateProgress(Math.min(95, current + Math.max(1, Math.ceil((95 - current) / 12))));
                }
            }, 500);
        });

        request.addEventListener("load", () => {
            let response;
            try {
                response = JSON.parse(request.responseText);
            } catch {
                let responseUrl;
                let submittedUrl;
                try {
                    responseUrl = new URL(request.responseURL);
                    submittedUrl = new URL(analysisUrl, window.location.href);
                } catch {
                    responseUrl = null;
                    submittedUrl = null;
                }

                const profileResultPath = submittedUrl?.pathname.replace(/analyze\/?$/, "");
                if (
                    request.status >= 200
                    && request.status < 300
                    && responseUrl
                    && submittedUrl
                    && responseUrl.origin === window.location.origin
                    && (
                        responseUrl.pathname === submittedUrl.pathname
                        || responseUrl.pathname.replace(/\/$/, "") === profileResultPath?.replace(/\/$/, "")
                    )
                    && responseUrl.searchParams.has("analysis")
                ) {
                    window.clearInterval(processingTimer);
                    status.textContent = "Analysis complete. Loading your result…";
                    updateProgress(100);
                    window.dispatchEvent(new CustomEvent("motion:success", {
                        detail: { element: submitButton },
                    }));
                    window.setTimeout(() => {
                        window.location.assign(responseUrl.href);
                    }, 350);
                    return;
                }

                hideLoader();
                feedback.textContent = request.status === 413
                    ? "This recording is too large to upload. Please choose a smaller audio file."
                    : responseUrl?.pathname.includes("/login/")
                        ? "Your sign-in session expired. Please sign in again, then retest the machine."
                        : `Analysis couldn't complete (HTTP ${request.status} at ${responseUrl?.pathname || "the analysis endpoint"}). Please try again or contact your administrator if this continues.`;
                feedback.hidden = false;
                return;
            }

            if (request.status >= 200 && request.status < 300 && response.redirect_url) {
                window.clearInterval(processingTimer);
                status.textContent = "Analysis complete. Loading your result…";
                updateProgress(100);
                window.dispatchEvent(new CustomEvent("motion:success", {
                    detail: { element: submitButton },
                }));
                window.setTimeout(() => {
                    window.location.assign(response.redirect_url);
                }, 350);
                return;
            }

            hideLoader();
            feedback.textContent = response.message || "We couldn't analyze this recording. Please try again.";
            feedback.hidden = false;
        });

        request.addEventListener("error", () => {
            hideLoader();
            feedback.textContent = "A network error interrupted the analysis. Check your connection and try again.";
            feedback.hidden = false;
        });

        request.addEventListener("abort", () => {
            hideLoader();
            feedback.textContent = "The analysis was interrupted. Please try again.";
            feedback.hidden = false;
        });

        request.send(new FormData(form));
    });
})();

(() => {
    const form = document.querySelector("[data-training-form]");
    const overlay = document.querySelector("[data-analysis-loader]");
    const ring = document.querySelector("[data-analysis-ring]");
    const percentLabel = document.querySelector("[data-analysis-percent]");
    const status = document.querySelector("[data-analysis-status]");
    const feedback = document.querySelector("[data-training-feedback]");
    const title = document.querySelector("#machine-loading-title");
    const kicker = document.querySelector("[data-loading-kicker]");
    const caption = document.querySelector("[data-loading-caption]");

    if (
        !form || !overlay || !ring || !percentLabel || !status || !feedback
        || !title || !kicker || !caption
    ) {
        return;
    }

    const submitButton = form.querySelector('button[type="submit"]');
    const loadingCard = overlay.querySelector(".machine-loading-card");
    let previousFocus = null;

    if (loadingCard) {
        loadingCard.tabIndex = -1;
    }

    function updateProgress(value) {
        const progress = Math.max(0, Math.min(100, Math.round(value)));
        ring.style.setProperty("--progress", `${progress * 3.6}deg`);
        percentLabel.textContent = `${progress}%`;
        ring.setAttribute("aria-valuenow", String(progress));
    }

    function showLoader() {
        previousFocus = document.activeElement;
        kicker.textContent = "CNN MODEL TRAINING";
        title.textContent = "Learning this machine's sound";
        caption.textContent = "Keep this page open while the recordings are learned.";
        status.textContent = "Starting model training…";
        updateProgress(0);
        overlay.hidden = false;
        document.body.classList.add("machine-is-processing");
        if (loadingCard) {
            loadingCard.focus();
        }
    }

    function hideLoader() {
        overlay.hidden = true;
        document.body.classList.remove("machine-is-processing");
        kicker.textContent = "AI SOUND ANALYSIS";
        title.textContent = "Analyzing your machine";
        caption.textContent = "Please keep this page open while we process your sound.";
        updateProgress(0);
        if (submitButton) {
            submitButton.disabled = false;
        }
        if (previousFocus && document.contains(previousFocus)) {
            previousFocus.focus();
        }
        previousFocus = null;
    }

    async function readJsonResponse(response, operation) {
        if (response.redirected) {
            throw new Error("Your sign-in session expired. Sign in again, then retry training.");
        }

        let data;
        try {
            data = await response.json();
        } catch {
            throw new Error(`Training couldn't continue (HTTP ${response.status}). Please retry.`);
        }
        if (!response.ok) {
            throw new Error(
                data.message
                || `${operation} couldn't continue (HTTP ${response.status}).`,
            );
        }
        return data;
    }

    function wait(milliseconds) {
        return new Promise((resolve) => window.setTimeout(resolve, milliseconds));
    }

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        feedback.hidden = true;
        feedback.textContent = "";
        if (submitButton) {
            submitButton.disabled = true;
        }
        showLoader();

        try {
            const startResponse = await fetch(
                form.getAttribute("action") || window.location.href,
                {
                    method: form.method || "POST",
                    headers: {
                        "X-Requested-With": "XMLHttpRequest",
                        Accept: "application/json",
                    },
                    body: new FormData(form),
                    credentials: "same-origin",
                },
            );
            const job = await readJsonResponse(startResponse, "Training request");
            if (!job.status_url) {
                throw new Error("The server did not return a training status URL. Please retry.");
            }

            while (true) {
                let statusResponse;
                try {
                    statusResponse = await fetch(job.status_url, {
                        headers: { Accept: "application/json" },
                        credentials: "same-origin",
                    });
                } catch {
                    status.textContent = "Connection interrupted. Reconnecting to training…";
                    await wait(2500);
                    continue;
                }

                const jobStatus = await readJsonResponse(statusResponse, "Training status");
                updateProgress(jobStatus.progress);
                status.textContent = jobStatus.message || "The model is learning your recordings…";

                if (jobStatus.status === "completed") {
                    status.textContent = "Training complete. Opening the trained model…";
                    updateProgress(100);
                    window.setTimeout(() => {
                        window.location.assign(jobStatus.redirect_url);
                    }, 450);
                    return;
                }
                if (jobStatus.status === "failed") {
                    throw new Error(jobStatus.error || "Training failed. Please retry.");
                }

                await wait(900);
            }
        } catch (error) {
            hideLoader();
            feedback.textContent = error instanceof Error
                ? error.message
                : "Training failed. Please retry.";
            feedback.hidden = false;
        }
    });
})();
