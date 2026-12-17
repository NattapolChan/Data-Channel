package cloudservice

import (
	"context"
	"errors"
	"strings"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
)

// Authenticator verifies a caller's bearer token and returns its identity (a robot or user id).
type Authenticator interface {
	Authenticate(token string) (identity string, err error)
}

type MockAuth struct{}

func (MockAuth) Authenticate(token string) (string, error) {
	if token == "" {
		return "", errors.New("missing bearer token")
	}
	return token, nil
}

// reads "authorization: Bearer <token>" from the metadata.
func identity(ctx context.Context, auth Authenticator) (string, error) {
	var token string
	if md, ok := metadata.FromIncomingContext(ctx); ok {
		if v := md.Get("authorization"); len(v) > 0 {
			token, _ = strings.CutPrefix(v[0], "Bearer ")
		}
	}
	id, err := auth.Authenticate(token)
	if err != nil {
		return "", status.Error(codes.Unauthenticated, err.Error())
	}
	return id, nil
}
