CREATE TABLE datanode (
	id INTEGER NOT NULL,
	data_node VARCHAR NOT NULL,
	CONSTRAINT pk_datanode PRIMARY KEY (id)
);

CREATE UNIQUE INDEX ix_datanode_data_node ON datanode (data_node);

CREATE TABLE dataset (
	id INTEGER NOT NULL,
	id_project_specific VARCHAR NOT NULL,
	project VARCHAR NOT NULL,
	model VARCHAR NOT NULL,
	institution VARCHAR NOT NULL,
	experiment VARCHAR NOT NULL,
	variant_label VARCHAR NOT NULL,
	variable VARCHAR NOT NULL,
	reporting_interval VARCHAR NOT NULL,
	grid_label VARCHAR,
	processing_id VARCHAR NOT NULL,
	CONSTRAINT pk_dataset PRIMARY KEY (id)
);

CREATE UNIQUE INDEX dataset_uniqueness_idx ON dataset (id_project_specific, project, model, institution, experiment, variant_label, variable, reporting_interval, coalesce(grid_label, ''), processing_id);

CREATE INDEX ix_dataset_id_project_specific ON dataset (id_project_specific);

CREATE TABLE datasetrawdoc (
	id INTEGER NOT NULL,
	esgf_doc_id VARCHAR NOT NULL,
	raw_json VARCHAR NOT NULL,
	raw_docs_format_tag VARCHAR NOT NULL,
	retrieved_at DATETIME NOT NULL,
	CONSTRAINT pk_datasetrawdoc PRIMARY KEY (id)
);

CREATE UNIQUE INDEX ix_datasetrawdoc_esgf_doc_id ON datasetrawdoc (esgf_doc_id);

CREATE TABLE searchapicallrecord (
	id INTEGER NOT NULL,
	created_at DATETIME NOT NULL,
	host VARCHAR NOT NULL,
	http_method VARCHAR NOT NULL,
	url VARCHAR NOT NULL,
	request_body VARCHAR,
	response_code INTEGER,
	success BOOLEAN NOT NULL,
	error VARCHAR,
	num_results INTEGER,
	response_time_seconds FLOAT NOT NULL,
	attempt_number INTEGER NOT NULL,
	CONSTRAINT pk_searchapicallrecord PRIMARY KEY (id)
);

CREATE INDEX ix_searchapicallrecord_created_at ON searchapicallrecord (created_at);

CREATE INDEX ix_searchapicallrecord_host ON searchapicallrecord (host);

CREATE TABLE storedrequirement (
	id INTEGER NOT NULL,
	requirement_hash VARCHAR NOT NULL,
	name VARCHAR NOT NULL,
	identity_json VARCHAR NOT NULL,
	created_at DATETIME NOT NULL,
	CONSTRAINT pk_storedrequirement PRIMARY KEY (id)
);

CREATE UNIQUE INDEX ix_storedrequirement_name ON storedrequirement (name);

CREATE UNIQUE INDEX ix_storedrequirement_requirement_hash ON storedrequirement (requirement_hash);

CREATE TABLE datasetversion (
	id INTEGER NOT NULL,
	dataset_id INTEGER NOT NULL,
	version VARCHAR NOT NULL,
	is_latest BOOLEAN NOT NULL,
	retracted BOOLEAN NOT NULL,
	CONSTRAINT pk_datasetversion PRIMARY KEY (id),
	CONSTRAINT uq_datasetversion_dataset_id_version UNIQUE (dataset_id, version),
	CONSTRAINT fk_datasetversion_dataset_id_dataset FOREIGN KEY(dataset_id) REFERENCES dataset (id)
);

CREATE INDEX ix_datasetversion_dataset_id ON datasetversion (dataset_id);

CREATE TABLE searchrun (
	id INTEGER NOT NULL,
	stored_requirement_id INTEGER NOT NULL,
	started_at DATETIME NOT NULL,
	finished_at DATETIME,
	complete BOOLEAN NOT NULL,
	CONSTRAINT pk_searchrun PRIMARY KEY (id),
	CONSTRAINT fk_searchrun_stored_requirement_id_storedrequirement FOREIGN KEY(stored_requirement_id) REFERENCES storedrequirement (id)
);

CREATE INDEX ix_searchrun_stored_requirement_id ON searchrun (stored_requirement_id);

CREATE TABLE datasetchange (
	id INTEGER NOT NULL,
	search_run_id INTEGER NOT NULL,
	baseline_run_id INTEGER,
	dataset_version_id INTEGER NOT NULL,
	change_type VARCHAR NOT NULL,
	detail_json VARCHAR,
	created_at DATETIME NOT NULL,
	CONSTRAINT pk_datasetchange PRIMARY KEY (id),
	CONSTRAINT fk_datasetchange_search_run_id_searchrun FOREIGN KEY(search_run_id) REFERENCES searchrun (id),
	CONSTRAINT fk_datasetchange_baseline_run_id_searchrun FOREIGN KEY(baseline_run_id) REFERENCES searchrun (id),
	CONSTRAINT fk_datasetchange_dataset_version_id_datasetversion FOREIGN KEY(dataset_version_id) REFERENCES datasetversion (id)
);

CREATE INDEX ix_datasetchange_baseline_run_id ON datasetchange (baseline_run_id);

CREATE INDEX ix_datasetchange_dataset_version_id ON datasetchange (dataset_version_id);

CREATE INDEX ix_datasetchange_search_run_id ON datasetchange (search_run_id);

CREATE TABLE datasetversionauxlink (
	id INTEGER NOT NULL,
	dataset_version_id INTEGER NOT NULL,
	aux_variable VARCHAR NOT NULL,
	status VARCHAR NOT NULL,
	aux_dataset_version_id INTEGER,
	linker VARCHAR NOT NULL,
	basis VARCHAR NOT NULL,
	candidates INTEGER NOT NULL,
	tied_dataset_version_ids VARCHAR NOT NULL,
	source VARCHAR NOT NULL,
	recorded_at DATETIME NOT NULL,
	CONSTRAINT pk_datasetversionauxlink PRIMARY KEY (id),
	CONSTRAINT uq_datasetversionauxlink_dataset_version_id_aux_variable UNIQUE (dataset_version_id, aux_variable),
	CONSTRAINT fk_datasetversionauxlink_dataset_version_id_datasetversion FOREIGN KEY(dataset_version_id) REFERENCES datasetversion (id),
	CONSTRAINT fk_datasetversionauxlink_aux_dataset_version_id_datasetversion FOREIGN KEY(aux_dataset_version_id) REFERENCES datasetversion (id)
);

CREATE INDEX ix_datasetversionauxlink_aux_dataset_version_id ON datasetversionauxlink (aux_dataset_version_id);

CREATE INDEX ix_datasetversionauxlink_aux_variable ON datasetversionauxlink (aux_variable);

CREATE INDEX ix_datasetversionauxlink_dataset_version_id ON datasetversionauxlink (dataset_version_id);

CREATE INDEX ix_datasetversionauxlink_status ON datasetversionauxlink (status);

CREATE TABLE datasetversiondatanodelink (
	id INTEGER NOT NULL,
	dataset_version_id INTEGER NOT NULL,
	data_node_id INTEGER NOT NULL,
	CONSTRAINT pk_datasetversiondatanodelink PRIMARY KEY (id),
	CONSTRAINT uq_datasetversiondatanodelink_dataset_version_id_data_node_id UNIQUE (dataset_version_id, data_node_id),
	CONSTRAINT fk_datasetversiondatanodelink_dataset_version_id_datasetversion FOREIGN KEY(dataset_version_id) REFERENCES datasetversion (id),
	CONSTRAINT fk_datasetversiondatanodelink_data_node_id_datanode FOREIGN KEY(data_node_id) REFERENCES datanode (id)
);

CREATE INDEX ix_datasetversiondatanodelink_data_node_id ON datasetversiondatanodelink (data_node_id);

CREATE INDEX ix_datasetversiondatanodelink_dataset_version_id ON datasetversiondatanodelink (dataset_version_id);

CREATE TABLE datasetversiontimerange (
	id INTEGER NOT NULL,
	dataset_version_id INTEGER NOT NULL,
	source VARCHAR NOT NULL,
	status VARCHAR NOT NULL,
	start FLOAT,
	end_exclusive FLOAT,
	units VARCHAR,
	calendar VARCHAR,
	is_contiguous BOOLEAN,
	n_files INTEGER,
	assumption VARCHAR,
	raw_doc_id INTEGER,
	recorded_at DATETIME NOT NULL,
	CONSTRAINT pk_datasetversiontimerange PRIMARY KEY (id),
	CONSTRAINT fk_datasetversiontimerange_dataset_version_id_datasetversion FOREIGN KEY(dataset_version_id) REFERENCES datasetversion (id),
	CONSTRAINT fk_datasetversiontimerange_raw_doc_id_datasetrawdoc FOREIGN KEY(raw_doc_id) REFERENCES datasetrawdoc (id)
);

CREATE UNIQUE INDEX datasetversiontimerange_identity_idx ON datasetversiontimerange (dataset_version_id, source, coalesce(units, ''));

CREATE INDEX ix_datasetversiontimerange_dataset_version_id ON datasetversiontimerange (dataset_version_id);

CREATE INDEX ix_datasetversiontimerange_raw_doc_id ON datasetversiontimerange (raw_doc_id);

CREATE INDEX ix_datasetversiontimerange_status ON datasetversiontimerange (status);

CREATE TABLE file (
	id INTEGER NOT NULL,
	dataset_version_id INTEGER NOT NULL,
	filename VARCHAR NOT NULL,
	size BIGINT,
	checksum VARCHAR,
	checksum_type VARCHAR,
	tracking_id VARCHAR,
	CONSTRAINT pk_file PRIMARY KEY (id),
	CONSTRAINT uq_file_dataset_version_id_filename UNIQUE (dataset_version_id, filename),
	CONSTRAINT fk_file_dataset_version_id_datasetversion FOREIGN KEY(dataset_version_id) REFERENCES datasetversion (id)
);

CREATE INDEX ix_file_dataset_version_id ON file (dataset_version_id);

CREATE TABLE rawdocversionlink (
	id INTEGER NOT NULL,
	raw_doc_id INTEGER NOT NULL,
	dataset_version_id INTEGER NOT NULL,
	CONSTRAINT pk_rawdocversionlink PRIMARY KEY (id),
	CONSTRAINT uq_rawdocversionlink_raw_doc_id_dataset_version_id UNIQUE (raw_doc_id, dataset_version_id),
	CONSTRAINT fk_rawdocversionlink_raw_doc_id_datasetrawdoc FOREIGN KEY(raw_doc_id) REFERENCES datasetrawdoc (id),
	CONSTRAINT fk_rawdocversionlink_dataset_version_id_datasetversion FOREIGN KEY(dataset_version_id) REFERENCES datasetversion (id)
);

CREATE INDEX ix_rawdocversionlink_dataset_version_id ON rawdocversionlink (dataset_version_id);

CREATE INDEX ix_rawdocversionlink_raw_doc_id ON rawdocversionlink (raw_doc_id);

CREATE TABLE searchrunleaf (
	id INTEGER NOT NULL,
	search_run_id INTEGER NOT NULL,
	roles_json VARCHAR NOT NULL,
	project VARCHAR NOT NULL,
	answered BOOLEAN NOT NULL,
	host VARCHAR,
	n_matches INTEGER,
	n_documents INTEGER NOT NULL,
	failure VARCHAR,
	CONSTRAINT pk_searchrunleaf PRIMARY KEY (id),
	CONSTRAINT fk_searchrunleaf_search_run_id_searchrun FOREIGN KEY(search_run_id) REFERENCES searchrun (id)
);

CREATE INDEX ix_searchrunleaf_search_run_id ON searchrunleaf (search_run_id);

CREATE TABLE searchrunversion (
	id INTEGER NOT NULL,
	search_run_id INTEGER NOT NULL,
	dataset_version_id INTEGER NOT NULL,
	retracted BOOLEAN NOT NULL,
	is_latest BOOLEAN NOT NULL,
	data_nodes_json VARCHAR NOT NULL,
	CONSTRAINT pk_searchrunversion PRIMARY KEY (id),
	CONSTRAINT uq_searchrunversion_search_run_id_dataset_version_id UNIQUE (search_run_id, dataset_version_id),
	CONSTRAINT fk_searchrunversion_search_run_id_searchrun FOREIGN KEY(search_run_id) REFERENCES searchrun (id),
	CONSTRAINT fk_searchrunversion_dataset_version_id_datasetversion FOREIGN KEY(dataset_version_id) REFERENCES datasetversion (id)
);

CREATE INDEX ix_searchrunversion_dataset_version_id ON searchrunversion (dataset_version_id);

CREATE INDEX ix_searchrunversion_search_run_id ON searchrunversion (search_run_id);

CREATE TABLE dataaccess (
	id INTEGER NOT NULL,
	dataset_version_id INTEGER NOT NULL,
	file_id INTEGER,
	data_node_id INTEGER NOT NULL,
	service VARCHAR NOT NULL,
	container_format VARCHAR NOT NULL,
	url VARCHAR NOT NULL,
	raw_json VARCHAR NOT NULL,
	CONSTRAINT pk_dataaccess PRIMARY KEY (id),
	CONSTRAINT uq_dataaccess_dataset_version_id_service_container_format_url UNIQUE (dataset_version_id, service, container_format, url),
	CONSTRAINT fk_dataaccess_dataset_version_id_datasetversion FOREIGN KEY(dataset_version_id) REFERENCES datasetversion (id),
	CONSTRAINT fk_dataaccess_file_id_file FOREIGN KEY(file_id) REFERENCES file (id),
	CONSTRAINT fk_dataaccess_data_node_id_datanode FOREIGN KEY(data_node_id) REFERENCES datanode (id)
);

CREATE INDEX ix_dataaccess_data_node_id ON dataaccess (data_node_id);

CREATE INDEX ix_dataaccess_dataset_version_id ON dataaccess (dataset_version_id);

CREATE INDEX ix_dataaccess_file_id ON dataaccess (file_id);

CREATE TABLE datasetversionparentinfo (
	id INTEGER NOT NULL,
	dataset_version_id INTEGER NOT NULL,
	source VARCHAR NOT NULL,
	resolution VARCHAR NOT NULL,
	parent_project VARCHAR,
	parent_activity VARCHAR,
	parent_model VARCHAR,
	parent_experiment VARCHAR,
	parent_variant_label VARCHAR,
	parent_time_units VARCHAR,
	branch_time_in_parent FLOAT,
	branch_time_in_child FLOAT,
	raw_doc_id INTEGER,
	file_id INTEGER,
	recorded_at DATETIME NOT NULL,
	resolved_at DATETIME,
	CONSTRAINT pk_datasetversionparentinfo PRIMARY KEY (id),
	CONSTRAINT uq_datasetversionparentinfo_dataset_version_id_source UNIQUE (dataset_version_id, source),
	CONSTRAINT fk_datasetversionparentinfo_dataset_version_id_datasetversion FOREIGN KEY(dataset_version_id) REFERENCES datasetversion (id),
	CONSTRAINT fk_datasetversionparentinfo_raw_doc_id_datasetrawdoc FOREIGN KEY(raw_doc_id) REFERENCES datasetrawdoc (id),
	CONSTRAINT fk_datasetversionparentinfo_file_id_file FOREIGN KEY(file_id) REFERENCES file (id)
);

CREATE INDEX ix_datasetversionparentinfo_dataset_version_id ON datasetversionparentinfo (dataset_version_id);

CREATE INDEX ix_datasetversionparentinfo_file_id ON datasetversionparentinfo (file_id);

CREATE INDEX ix_datasetversionparentinfo_raw_doc_id ON datasetversionparentinfo (raw_doc_id);

CREATE INDEX ix_datasetversionparentinfo_resolution ON datasetversionparentinfo (resolution);

CREATE TABLE datasetversiontimeaxis (
	id INTEGER NOT NULL,
	dataset_version_id INTEGER NOT NULL,
	source VARCHAR NOT NULL,
	units VARCHAR NOT NULL,
	calendar VARCHAR,
	file_id INTEGER,
	recorded_at DATETIME NOT NULL,
	CONSTRAINT pk_datasetversiontimeaxis PRIMARY KEY (id),
	CONSTRAINT uq_datasetversiontimeaxis_dataset_version_id_source UNIQUE (dataset_version_id, source),
	CONSTRAINT fk_datasetversiontimeaxis_dataset_version_id_datasetversion FOREIGN KEY(dataset_version_id) REFERENCES datasetversion (id),
	CONSTRAINT fk_datasetversiontimeaxis_file_id_file FOREIGN KEY(file_id) REFERENCES file (id)
);

CREATE INDEX ix_datasetversiontimeaxis_dataset_version_id ON datasetversiontimeaxis (dataset_version_id);

CREATE INDEX ix_datasetversiontimeaxis_file_id ON datasetversiontimeaxis (file_id);

CREATE TABLE filetimerange (
	id INTEGER NOT NULL,
	file_id INTEGER NOT NULL,
	source VARCHAR NOT NULL,
	start_raw VARCHAR NOT NULL,
	end_raw VARCHAR NOT NULL,
	start FLOAT,
	end_exclusive FLOAT,
	units VARCHAR,
	calendar VARCHAR,
	calendar_raw VARCHAR,
	assumption VARCHAR,
	recorded_at DATETIME NOT NULL,
	CONSTRAINT pk_filetimerange PRIMARY KEY (id),
	CONSTRAINT uq_filetimerange_file_id_source UNIQUE (file_id, source),
	CONSTRAINT fk_filetimerange_file_id_file FOREIGN KEY(file_id) REFERENCES file (id)
);

CREATE INDEX ix_filetimerange_file_id ON filetimerange (file_id);

CREATE TABLE localheaderreadrecord (
	id INTEGER NOT NULL,
	created_at DATETIME NOT NULL,
	file_id INTEGER NOT NULL,
	local_path VARCHAR NOT NULL,
	outcome VARCHAR,
	error VARCHAR,
	bytes_read BIGINT NOT NULL,
	n_reads INTEGER NOT NULL,
	seconds FLOAT NOT NULL,
	CONSTRAINT pk_localheaderreadrecord PRIMARY KEY (id),
	CONSTRAINT fk_localheaderreadrecord_file_id_file FOREIGN KEY(file_id) REFERENCES file (id)
);

CREATE INDEX ix_localheaderreadrecord_created_at ON localheaderreadrecord (created_at);

CREATE INDEX ix_localheaderreadrecord_file_id ON localheaderreadrecord (file_id);

CREATE INDEX ix_localheaderreadrecord_outcome ON localheaderreadrecord (outcome);

CREATE TABLE datanodecallrecord (
	id INTEGER NOT NULL,
	created_at DATETIME NOT NULL,
	data_node_id INTEGER NOT NULL,
	file_id INTEGER,
	data_access_id INTEGER,
	url VARCHAR NOT NULL,
	http_method VARCHAR NOT NULL,
	response_code INTEGER,
	outcome VARCHAR NOT NULL,
	error VARCHAR,
	bytes_transferred BIGINT NOT NULL,
	seconds FLOAT NOT NULL,
	attempt_number INTEGER NOT NULL,
	resumed BOOLEAN NOT NULL,
	CONSTRAINT pk_datanodecallrecord PRIMARY KEY (id),
	CONSTRAINT fk_datanodecallrecord_data_node_id_datanode FOREIGN KEY(data_node_id) REFERENCES datanode (id),
	CONSTRAINT fk_datanodecallrecord_file_id_file FOREIGN KEY(file_id) REFERENCES file (id),
	CONSTRAINT fk_datanodecallrecord_data_access_id_dataaccess FOREIGN KEY(data_access_id) REFERENCES dataaccess (id)
);

CREATE INDEX ix_datanodecallrecord_created_at ON datanodecallrecord (created_at);

CREATE INDEX ix_datanodecallrecord_data_access_id ON datanodecallrecord (data_access_id);

CREATE INDEX ix_datanodecallrecord_data_node_id ON datanodecallrecord (data_node_id);

CREATE INDEX ix_datanodecallrecord_file_id ON datanodecallrecord (file_id);

CREATE INDEX ix_datanodecallrecord_outcome ON datanodecallrecord (outcome);

CREATE TABLE datasetparentlink (
	id INTEGER NOT NULL,
	parent_info_id INTEGER NOT NULL,
	child_dataset_version_id INTEGER NOT NULL,
	parent_dataset_id INTEGER NOT NULL,
	parent_dataset_version_id INTEGER NOT NULL,
	version_choice VARCHAR NOT NULL,
	CONSTRAINT pk_datasetparentlink PRIMARY KEY (id),
	CONSTRAINT fk_datasetparentlink_parent_info_id_datasetversionparentinfo FOREIGN KEY(parent_info_id) REFERENCES datasetversionparentinfo (id),
	CONSTRAINT fk_datasetparentlink_child_dataset_version_id_datasetversion FOREIGN KEY(child_dataset_version_id) REFERENCES datasetversion (id),
	CONSTRAINT fk_datasetparentlink_parent_dataset_id_dataset FOREIGN KEY(parent_dataset_id) REFERENCES dataset (id),
	CONSTRAINT fk_datasetparentlink_parent_dataset_version_id_datasetversion FOREIGN KEY(parent_dataset_version_id) REFERENCES datasetversion (id)
);

CREATE INDEX ix_datasetparentlink_child_dataset_version_id ON datasetparentlink (child_dataset_version_id);

CREATE INDEX ix_datasetparentlink_parent_dataset_id ON datasetparentlink (parent_dataset_id);

CREATE INDEX ix_datasetparentlink_parent_dataset_version_id ON datasetparentlink (parent_dataset_version_id);

CREATE UNIQUE INDEX ix_datasetparentlink_parent_info_id ON datasetparentlink (parent_info_id);

CREATE INDEX ix_datasetparentlink_version_choice ON datasetparentlink (version_choice);

CREATE TABLE datasetversionbranchpoint (
	id INTEGER NOT NULL,
	parent_info_id INTEGER NOT NULL,
	child_dataset_version_id INTEGER NOT NULL,
	in_parent FLOAT NOT NULL,
	in_parent_units VARCHAR NOT NULL,
	in_parent_calendar VARCHAR,
	in_child FLOAT,
	in_child_units VARCHAR,
	in_child_calendar VARCHAR,
	assumption VARCHAR,
	parent_axis_id INTEGER,
	parent_range_id INTEGER,
	child_axis_id INTEGER,
	child_range_id INTEGER,
	recorded_at DATETIME NOT NULL,
	CONSTRAINT pk_datasetversionbranchpoint PRIMARY KEY (id),
	CONSTRAINT fk_datasetversionbranchpoint_parent_info_id_datasetversionparentinfo FOREIGN KEY(parent_info_id) REFERENCES datasetversionparentinfo (id),
	CONSTRAINT fk_datasetversionbranchpoint_child_dataset_version_id_datasetversion FOREIGN KEY(child_dataset_version_id) REFERENCES datasetversion (id),
	CONSTRAINT fk_datasetversionbranchpoint_parent_axis_id_datasetversiontimeaxis FOREIGN KEY(parent_axis_id) REFERENCES datasetversiontimeaxis (id),
	CONSTRAINT fk_datasetversionbranchpoint_parent_range_id_datasetversiontimerange FOREIGN KEY(parent_range_id) REFERENCES datasetversiontimerange (id),
	CONSTRAINT fk_datasetversionbranchpoint_child_axis_id_datasetversiontimeaxis FOREIGN KEY(child_axis_id) REFERENCES datasetversiontimeaxis (id),
	CONSTRAINT fk_datasetversionbranchpoint_child_range_id_datasetversiontimerange FOREIGN KEY(child_range_id) REFERENCES datasetversiontimerange (id)
);

CREATE UNIQUE INDEX datasetversionbranchpoint_identity_idx ON datasetversionbranchpoint (parent_info_id, in_parent_units, coalesce(in_child_units, ''));

CREATE INDEX ix_datasetversionbranchpoint_child_axis_id ON datasetversionbranchpoint (child_axis_id);

CREATE INDEX ix_datasetversionbranchpoint_child_dataset_version_id ON datasetversionbranchpoint (child_dataset_version_id);

CREATE INDEX ix_datasetversionbranchpoint_child_range_id ON datasetversionbranchpoint (child_range_id);

CREATE INDEX ix_datasetversionbranchpoint_parent_axis_id ON datasetversionbranchpoint (parent_axis_id);

CREATE INDEX ix_datasetversionbranchpoint_parent_info_id ON datasetversionbranchpoint (parent_info_id);

CREATE INDEX ix_datasetversionbranchpoint_parent_range_id ON datasetversionbranchpoint (parent_range_id);

CREATE TABLE download (
	id INTEGER NOT NULL,
	file_id INTEGER NOT NULL,
	status VARCHAR NOT NULL,
	path VARCHAR,
	size_bytes BIGINT,
	checksum_verified BOOLEAN NOT NULL,
	checksum_type_used VARCHAR,
	served_by_data_access_id INTEGER,
	attempts INTEGER NOT NULL,
	last_error VARCHAR,
	queued_at DATETIME NOT NULL,
	started_at DATETIME,
	finished_at DATETIME,
	CONSTRAINT pk_download PRIMARY KEY (id),
	CONSTRAINT fk_download_file_id_file FOREIGN KEY(file_id) REFERENCES file (id),
	CONSTRAINT fk_download_served_by_data_access_id_dataaccess FOREIGN KEY(served_by_data_access_id) REFERENCES dataaccess (id)
);

CREATE UNIQUE INDEX ix_download_file_id ON download (file_id);

CREATE INDEX ix_download_served_by_data_access_id ON download (served_by_data_access_id);

CREATE INDEX ix_download_status ON download (status);

CREATE TABLE filemetadatadoc (
	id INTEGER NOT NULL,
	file_id INTEGER NOT NULL,
	global_attributes VARCHAR NOT NULL,
	variable_attributes VARCHAR NOT NULL,
	layout VARCHAR NOT NULL,
	file_size BIGINT NOT NULL,
	data_node_id INTEGER,
	data_access_id INTEGER,
	url VARCHAR,
	local_path VARCHAR,
	retrieved_at DATETIME NOT NULL,
	CONSTRAINT pk_filemetadatadoc PRIMARY KEY (id),
	CONSTRAINT fk_filemetadatadoc_file_id_file FOREIGN KEY(file_id) REFERENCES file (id),
	CONSTRAINT fk_filemetadatadoc_data_node_id_datanode FOREIGN KEY(data_node_id) REFERENCES datanode (id),
	CONSTRAINT fk_filemetadatadoc_data_access_id_dataaccess FOREIGN KEY(data_access_id) REFERENCES dataaccess (id)
);

CREATE INDEX ix_filemetadatadoc_data_access_id ON filemetadatadoc (data_access_id);

CREATE INDEX ix_filemetadatadoc_data_node_id ON filemetadatadoc (data_node_id);

CREATE UNIQUE INDEX ix_filemetadatadoc_file_id ON filemetadatadoc (file_id);

CREATE TABLE headerreadcallrecord (
	id INTEGER NOT NULL,
	created_at DATETIME NOT NULL,
	data_node_id INTEGER NOT NULL,
	file_id INTEGER,
	data_access_id INTEGER,
	url VARCHAR NOT NULL,
	http_method VARCHAR NOT NULL,
	response_code INTEGER,
	outcome VARCHAR NOT NULL,
	error VARCHAR,
	bytes_requested INTEGER NOT NULL,
	bytes_transferred BIGINT NOT NULL,
	seconds FLOAT NOT NULL,
	attempt_number INTEGER NOT NULL,
	range_honoured BOOLEAN NOT NULL,
	CONSTRAINT pk_headerreadcallrecord PRIMARY KEY (id),
	CONSTRAINT fk_headerreadcallrecord_data_node_id_datanode FOREIGN KEY(data_node_id) REFERENCES datanode (id),
	CONSTRAINT fk_headerreadcallrecord_file_id_file FOREIGN KEY(file_id) REFERENCES file (id),
	CONSTRAINT fk_headerreadcallrecord_data_access_id_dataaccess FOREIGN KEY(data_access_id) REFERENCES dataaccess (id)
);

CREATE INDEX ix_headerreadcallrecord_created_at ON headerreadcallrecord (created_at);

CREATE INDEX ix_headerreadcallrecord_data_access_id ON headerreadcallrecord (data_access_id);

CREATE INDEX ix_headerreadcallrecord_data_node_id ON headerreadcallrecord (data_node_id);

CREATE INDEX ix_headerreadcallrecord_file_id ON headerreadcallrecord (file_id);

CREATE INDEX ix_headerreadcallrecord_outcome ON headerreadcallrecord (outcome);
