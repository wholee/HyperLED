current_dir = $(shell pwd)
container_name = hyperhdr-builder

.PHONY: all rebuild clean

# Build HyperHDR and AppImage
all: clean
	cp -f $(current_dir)/artifacts.lock.json $(current_dir)/backend/artifacts.lock.json
	cp -f $(current_dir)/scripts/fetch_artifacts.py $(current_dir)/backend/fetch_artifacts.py
	docker build --no-cache -t $(container_name) -f $(current_dir)/backend/Dockerfile $(current_dir)/backend; \
		rc=$$?; rm -f $(current_dir)/backend/artifacts.lock.json $(current_dir)/backend/fetch_artifacts.py; exit $$rc
	mkdir -p $(current_dir)/backend/out
	docker run --rm -v $(current_dir)/backend/out:/backend/out $(container_name)

# Rebuild image from scratch
rebuild:
	docker rmi $(container_name) || true
	make all

# Clean output folder
clean:
	rm -rf backend/out/*