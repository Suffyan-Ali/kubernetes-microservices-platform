FROM scratch
COPY --chmod=0555 .lab/parcel /parcel
USER 10001:10001
ENTRYPOINT ["/parcel"]
