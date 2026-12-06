current_dir = $(shell pwd)
container_name = hyperhdr-builder

.PHONY: all rebuild clean

# Build HyperHDR and AppImage
all: clean
	docker build --no-cache -t $(container_name) .
	mkdir -p $(current_dir)/backend/out
	docker run --rm -v $(current_dir)/backend/out:/backend/out $(container_name)

# Rebuild image from scratch
rebuild:
	docker rmi $(container_name) || true
	make all

# Clean output folder
clean:
	rm -rf backend/out/*