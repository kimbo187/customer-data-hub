FROM apache/airflow:3.4.1-python3.12

# A new volume gets the owner of the folder it is mounted on.
USER root
RUN install -d -o airflow -g 0 /inbox /opt/hub
USER airflow

WORKDIR /opt/hub
COPY --chown=airflow:0 pyproject.toml ./
COPY --chown=airflow:0 src ./src
# Airflow's own constraints keep our packages on versions that Airflow is tested with.
RUN pip install --no-cache-dir . \
    --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-3.4.1/constraints-3.12.txt"
COPY --chown=airflow:0 contracts ./contracts
COPY --chown=airflow:0 dags /opt/airflow/dags
