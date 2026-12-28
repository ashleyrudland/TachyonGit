# Build with the Git v2.54.0 source tree in git-src/ and this project in app/.
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential ca-certificates curl git python3 perl libcurl4-openssl-dev \
    libssl-dev libexpat1-dev zlib1g-dev libpcre2-dev gettext openssh-client \
    apache2 apache2-utils libapache2-mod-perl2 gpg gpgsm gnupg subversion \
    libsvn-perl libemail-valid-perl libauthen-sasl-perl libio-socket-ssl-perl \
    libwww-perl libmailtools-perl libyaml-perl libcgi-pm-perl \
    locales unzip zip rsync cvs cvsps time jq ed bsdextrautils \
    diffutils patch libdbd-sqlite3-perl tk tcl xz-utils bzip2 less sudo \
    && locale-gen en_US.UTF-8 && rm -rf /var/lib/apt/lists/*
COPY git-src/ /upstream/
WORKDIR /upstream
RUN make -j8 prefix=/opt/git USE_LIBPCRE2=YesPlease all build-unit-tests > /tmp/git-build.log && \
    make -j6 prefix=/opt/git USE_LIBPCRE2=YesPlease install > /tmp/git-install.log && \
    /opt/git/bin/git --version && chown -R ubuntu:ubuntu /upstream
COPY app/ /client/
WORKDIR /client
RUN make bootstrap && make -j2 && mkdir /results && chown ubuntu:ubuntu /results
# Apache and some test fixtures clear TACHYON_GIT. Keep both ways of
# finding Git on the same upstream build, entirely inside the test image.
RUN ln -sf /opt/git/bin/git /usr/bin/git
USER ubuntu
ENV HOME=/home/ubuntu TACHYON_GIT=/opt/git/bin/git
WORKDIR /upstream/t
