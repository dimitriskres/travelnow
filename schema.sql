
-- CREATE TABLE threads
-- (
--     id CHAR(4),
--     PRIMARY KEY (id)
-- );

CREATE TABLE responses
(
    id SERIAL,
    openai_id VARCHAR(256),
    thread_id CHAR(4),
    PRIMARY KEY (id)
);

CREATE TABLE ids
(
    fake_id SERIAL,
    real_id VARCHAR(512),
    PRIMARY KEY (fake_id),
    UNIQUE (real_id)
);