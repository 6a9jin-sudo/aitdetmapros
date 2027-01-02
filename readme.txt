AITDETMAPROS — PROJECT SETUP AND MODULE GUIDE
============================================

This guide covers setting up the project on a new computer, running it locally,
and explaining its modules and main workflows to teammates.


1. PROJECT REQUIREMENTS
-----------------------

- Python 3.10, 64-bit, is the recommended runtime for this project.
- Run commands from the project root: the folder containing manage.py.
- The database is SQLite; no separate database server is needed for local use.
- The current frontend uses Django templates, CSS, and JavaScript. No Node.js
  or npm install is required.
- TensorFlow and audio decoding packages can be platform-sensitive. Install
  Python packages in a virtual environment as shown below.


2. INSTALL AND RUN ON WINDOWS (POWERSHELL)
------------------------------------------

Open the project folder in VS Code, then open Terminal > New Terminal. Confirm
that the terminal is in the folder containing manage.py:

    Get-Location
    Test-Path .\manage.py
    py -3.10 --version

Create a separate environment for this project and install its dependencies:

    py -3.10 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install --upgrade pip
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt

The virtual environment's Python executable is used directly, so PowerShell
script activation is not required.

Check the configuration, apply database migrations, optionally create an
administrator account, and start the development server:

    .\.venv\Scripts\python.exe manage.py check
    .\.venv\Scripts\python.exe manage.py migrate
    .\.venv\Scripts\python.exe manage.py createsuperuser
    .\.venv\Scripts\python.exe manage.py runserver

Open http://127.0.0.1:8000/ in a browser. Stop the server with Ctrl+C.
In VS Code, choose the project interpreter:
    .venv\Scripts\python.exe
Use Ctrl+Shift+P > Python: Select Interpreter.


3. INSTALL AND RUN ON macOS OR LINUX
------------------------------------

Run these commands from the project root:

    python3.10 --version
    python3.10 -m venv .venv
    source .venv/bin/activate
    python -m pip install --upgrade pip
    python -m pip install -r requirements.txt
    python manage.py check
    python manage.py migrate
    python manage.py createsuperuser
    python manage.py runserver

Open http://127.0.0.1:8000/. Stop the server with Ctrl+C. Select the
.venv/bin/python interpreter in VS Code.


4. DEPENDENCIES
---------------

Install the packages listed in requirements.txt with:

    python -m pip install -r requirements.txt

On Windows, use the virtual-environment Python shown in section 2 instead.

Direct project dependencies:

- Django: web framework, URL routing, templates, authentication, sessions,
  database models, migrations, admin pages, and development server.
- django-allauth: account and social-authentication flows. Google sign-in is
  enabled when its credentials are configured; other listed providers are not
  fully configured by the current project settings.
- phonenumbers: validates and normalizes international phone numbers.
- Pillow: image processing for profile pictures and machine images.
- librosa: loads audio, resamples it, trims silence, and creates log-Mel
  spectrogram features. It installs supporting audio and numerical packages,
  including NumPy, audioread, and SoundFile.
- tensorflow: Keras CNN training and loading/saving trained models.
- reportlab: creates downloadable PDF analysis reports.


5. OPTIONAL LOCAL CONFIGURATION
-------------------------------

The local development settings default to DEBUG=true and a development-only
secret. These defaults are for local testing only, not production.

Google sign-in is optional. Set credentials in the same terminal before
starting Django; do not commit real credentials to source control:

PowerShell:
    $env:GOOGLE_OAUTH_CLIENT_ID = "your-client-id"
    $env:GOOGLE_OAUTH_CLIENT_SECRET = "your-client-secret"

macOS/Linux:
    export GOOGLE_OAUTH_CLIENT_ID="your-client-id"
    export GOOGLE_OAUTH_CLIENT_SECRET="your-client-secret"

The app reads these environment variable names directly; it does not load a
.env file. Without both Google values, the local username/password flow still
works and Google sign-in remains disabled.

For a deployed environment, set DJANGO_DEBUG=false, DJANGO_SECRET_KEY to a
private random value, and DJANGO_ALLOWED_HOSTS to the actual host names. Never
use the development secret or DEBUG=true for a public deployment.

Production security defaults are enabled when DEBUG=false: HTTPS redirects,
HSTS, secure session/CSRF cookies, and strict browser security headers. These
defaults can be adjusted with DJANGO_SECURE_SSL_REDIRECT,
DJANGO_SECURE_HSTS_SECONDS, DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS,
DJANGO_SECURE_HSTS_PRELOAD, DJANGO_SESSION_COOKIE_SECURE, and
DJANGO_CSRF_COOKIE_SECURE. Set DJANGO_TRUST_PROXY_SSL=true only when a trusted
reverse proxy supplies HTTP_X_FORWARDED_PROTO=https.


6. USEFUL DEVELOPMENT COMMANDS
------------------------------

Run the automated test suite:

    python manage.py test

Check Django settings and installed apps:

    python manage.py check

After changing a model, create and apply a migration:

    python manage.py makemigrations
    python manage.py migrate

Do not run makemigrations just to set up a fresh checkout; the checked-in
migrations are applied by migrate.

On Windows, prefix each command with .\.venv\Scripts\python.exe when the
virtual environment has not been activated. On macOS/Linux, activate .venv
first as in section 3.


7. MODULE-BY-MODULE GUIDE
-------------------------

Project package: aitdetmapros/
- settings.py: installed apps, middleware, SQLite database, media/static paths,
  login redirects, security environment variables, and Google OAuth settings.
- urls.py: connects the custom application/admin routes and django-allauth.
- asgi.py and wsgi.py: application entry points for ASGI/WSGI servers.

Application package: aitdetmaprosapp/
- models.py: database records for user profiles, machine profiles, labeled
  audio samples, versioned CNN models, audio analyses, and user ratings.
- forms.py: account/profile forms, international phone validation, machine and
  audio upload validation, and rating forms.
- views.py: user-facing registration/login/profile flows, machine pages,
  reference audio uploads, model training, sound tests, ratings, and reports.
- audio_analysis.py: audio preprocessing, CNN construction/training, model
  versioning, and prediction. It converts each recording to a normalized
  64-band by 256-frame log-Mel input before CNN inference.
- machine_services.py: deletion helpers that remove machine/user records and
  their associated uploaded files consistently.
- report_generation.py: builds the downloadable PDF report with test scores,
  machine/model details, and a safety disclaimer.
- admin_forms.py, admin_views.py, admin_urls.py: custom administrator forms,
  dashboard, user management, and machine/analysis views.
- migrations/: database schema history applied by manage.py migrate.
- tests.py: automated tests for forms, accounts, machine workflows, reports,
  and administrator behavior.

Other project folders:
- templates/: Django HTML pages for authentication, profiles, machines,
  reports, and administrator screens.
- static/: CSS and JavaScript served by the application.
- media/: locally uploaded profile images, machine images, audio samples,
  trained models, and test recordings.
- db.sqlite3: local SQLite database. Each developer may use a separate local
  database; do not assume database or media uploads are synchronized by Git.
- manage.py: command-line entry point for Django management commands.
- requirements.txt: machine-readable Python dependency list used by pip.


8. MAIN APPLICATION WORKFLOW
----------------------------

1. A user registers with an email, password, role, company, and international
   phone number. Forms validate input and create a Django User plus UserProfile.
   The roles are Machine Operator and Maintenance Technician; admin access is
   managed separately.
2. A Maintenance Technician creates a machine profile and adds recordings
   labeled normal or abnormal. The current training workflow requires at least
   five recordings in each class.
3. The technician trains the machine's model. Audio is decoded, converted to
   mono 22,050 Hz, trimmed, transformed into log-Mel features, and used to train
   a TensorFlow/Keras convolutional neural network for up to 80 epochs using
   balanced class weights, held-out validation, early stopping, and streamed
   batches to keep memory bounded. Each successful training creates a numbered
   model version. Five recordings per class is only the minimum needed to train;
   use varied recordings from the same machine for dependable real-world results.
4. Machine Operators and Maintenance Technicians can submit a test recording
   only when a current trained model exists. If reference recordings changed
   or classifier processing was updated after training, the model must be
   trained again. Existing models are marked out of date after classifier
   updates and cannot silently serve predictions.
5. The app stores the prediction, normal/abnormal scores, recording, and model
   version as an analysis. Users can view a report, download a PDF, and
   operators can rate a machine profile.
6. Administrators manage users and machine records through the custom
   administrator pages.

The model's scores are estimates, bounded between 1% and 99% to avoid implying
absolute certainty. They are not calibrated probabilities, a safety
certification, or a replacement for inspection by a qualified technician.


9. RENDER IMAGE STORAGE AND ADMIN BOOTSTRAP
-------------------------

For durable profile pictures and machine images, create a Cloudinary account
and set CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, and CLOUDINARY_API_SECRET
as private Render environment variables. Image uploads use Cloudinary when all
three are configured; otherwise local development uses MEDIA_ROOT. Machine
reference/test audio uses Cloudinary's video storage and trained `.keras`
models use raw storage. Existing local uploads are not copied automatically,
so re-upload them after enabling Cloudinary. Training runs as a background
task with database-backed status and real sample, batch, and epoch progress;
the browser polls that status while training continues. Keep Render's web
service at one Gunicorn worker and limit TensorFlow threads on free instances.
Audio preprocessing, CNN training, and prediction run in separate short-lived
processes so TensorFlow and librosa do not remain resident together in Gunicorn.
The root `.python-version` file pins Render to Python 3.12, which has
TensorFlow 2.20 wheels. On a persistent database, jobs left active by an
instance restart are reported as failed after ten minutes so they can be retried.

Render's local filesystem and default SQLite database are ephemeral and can
be cleared when the instance restarts. For persistent user, machine, sample,
and training-job records, create a free PostgreSQL database (for example on
Neon) and set its connection string as the private `DATABASE_URL` variable on
Render. The application already accepts PostgreSQL URLs. Profile/image/audio
files and trained models use Cloudinary when all three Cloudinary variables
are configured.

The local SQLite database and its superusers are not published with the source
code. To create an administrator on Render, set DJANGO_BOOTSTRAP_ADMIN_EMAIL
and DJANGO_BOOTSTRAP_ADMIN_PASSWORD as private service environment variables.
Use this start command:

    python manage.py migrate && python manage.py bootstrap_admin && gunicorn aitdetmapros.wsgi:application --workers 1 --threads 2

The command creates an active superuser only when the configured email is
unused. It never promotes a regular account or changes an existing
administrator's password. Sign in at /admin/login/ using the configured email
and password. Do not commit or share the password.

When using a persistent database, remove the bootstrap variables after the
administrator is created. The default Render SQLite filesystem is temporary;
if it is reset, leaving these variables configured lets the command recreate
the administrator, but other users and application data will not be restored.


10. TEAM HANDOFF NOTES
---------------------

Share the source code and requirements.txt. Each teammate should create their
own .venv and install dependencies with pip; virtual environments are not
portable between computers. Apply migrations after installation. Keep
credentials and real user uploads private, and transfer db.sqlite3/media only
when the team intentionally needs that local data.

For a fresh Git checkout, install 64-bit Python 3.10 and follow the setup
section for that computer's operating system. The .gitignore file excludes
.venv, so Git will not transfer the installed packages; create a new .venv and
install requirements.txt on each computer. Package installation requires
internet access. The project is intended to use the same Python version across
computers, and audio/TensorFlow packages can behave differently across
operating systems.


11. ORACLE CLOUD ALWAYS FREE DEPLOYMENT
---------------------------------------

The repository includes an ARM64 Docker deployment for an Oracle Cloud
Ampere A1 VM. Oracle Always Free currently allows up to 2 OCPUs, 12 GB RAM,
and 200 GB total block-volume storage (including the boot disk) in the
account's home region. Availability is capacity-limited, and Oracle can
reclaim instances that remain below its CPU, network, and memory utilization
thresholds for seven days. Signup requires payment-card identity verification;
keep the VM and storage within the Always Free limits.

Create an Always Free-eligible Ubuntu ARM64 A1 instance with 2 OCPUs and
12 GB RAM. Use `deploy/oci-cloud-init.yaml` as its cloud-init user data to
install Docker Compose. In the VCN security list or network security group,
allow inbound TCP 80 and 443 from the internet and restrict SSH (TCP 22) to
your own IP address.

Point a domain you control, or a free DuckDNS hostname, at the VM's public IP.
Caddy obtains and renews HTTPS certificates automatically; ports 80 and 443
must be reachable for certificate issuance. Set `SITE_HOST` and
`DJANGO_ALLOWED_HOSTS` to that hostname.

After the OCI deployment files are present in the repository, connect to the
VM and clone the repository into `/opt/aitdetmapros`:

    git clone https://github.com/6a9jin-sudo/aitdetmapros.git /opt/aitdetmapros
    cd /opt/aitdetmapros

Create the private environment file:

    cp .env.oci.example .env.oci
    chmod 600 .env.oci
    nano .env.oci

Set `DATABASE_URL` to a persistent PostgreSQL URL reachable from the VM,
`DJANGO_SECRET_KEY` to a newly generated secret, and the host variables above.
To keep existing Cloudinary-hosted uploads and trained models accessible, enter
the existing Cloudinary credentials directly in `.env.oci`. Without them, only
files present in the local media volume are available. Keep `.env.oci` private
and never commit it. Do not use SQLite for a production deployment. If the
current database provider restricts connections by IP, allow the VM's public IP
or use that provider's external connection URL.

Build and start the site with:

    sudo docker compose --env-file .env.oci -f compose.oci.yaml up -d --build
    sudo docker compose --env-file .env.oci -f compose.oci.yaml logs -f web caddy

The web container runs migrations and the optional administrator bootstrap
before starting Gunicorn. The database must be configured before the first
start; reusing the existing PostgreSQL URL preserves the current accounts and
machine data. Docker volumes preserve locally stored media and Caddy's TLS
certificates across container restarts.

The machine-audio form currently limits each recording to 25 MB. More VM RAM
or disk does not raise that application-level upload limit.

Migrations create the database schema, but they do not copy existing users,
machine profiles, analyses, or trained models. To continue with the same local
data, securely transfer db.sqlite3 and the complete media folder together.
Treat these files as private because they can contain user information and
uploaded recordings. The current .gitignore excludes .venv, Python cache files,
db.sqlite3, media, staticfiles, .env files, and logs.
